from proctor_fixture import checks, photo
import io
import base64
import os
import tempfile
import time
import uuid
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api import grading, intelligence, proctoring, runner, store
from api.catalog import TEMPLATES
from api.main import app, grade_submission, initial, process_due_assessments

class AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = patch.multiple(store, SQLITE_PATH=Path(self.temp.name) / "assessment.sqlite", DATABASE_URL="")
        self.settings.start()
        self.environment = patch.dict(os.environ, {"ADMIN_ACCESS_KEY": "local-integration-test",
                                                  "PROOFLOOP_ASSESSMENT_WORKER": "0", "PROOFLOOP_PROCTORING": "0"})
        self.environment.start()
        self.client = TestClient(app)
        self.client.__enter__()
        response = self.client.post("/v1/challenges/retry-scheduler/join", json={"candidate": "Integration Candidate"})
        self.assertEqual(response.status_code, 201)
        credentials = response.json()
        self.sid = "/v1/sessions/" + credentials["session"]["id"]
        self.headers = {"X-Session-Key": credentials["access"]}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.environment.stop()
        self.settings.stop()
        self.temp.cleanup()

    def apply_ai(self, code, prompt="Normalize negative delays to a nonnegative value."):
        usage = {"input": 100, "output": 50, "cached": 0}
        with patch.object(intelligence, "generate", return_value=("Proposed change.", code, usage)):
            response = self.client.post(self.sid + "/prompt", headers=self.headers, json={"prompt": prompt})
        self.assertEqual(response.status_code, 200, response.text)
        turn_id = response.json()["turns"][-1]["id"]
        applied = self.client.post(self.sid + "/apply/" + turn_id, headers=self.headers)
        self.assertEqual(applied.status_code, 200, applied.text)
        return applied.json()

    def proctored_attempt(self):
        with patch.dict(os.environ, {"PROOFLOOP_PROCTORING": "1"}):
            opened = initial(TEMPLATES[0], "Proctor test")
            store.create_session(opened)
        key = opened["id"]
        headers = {"X-Session-Key": opened["access"]}
        browser = {"client": str(uuid.uuid4()), "consent": True, "camera": True, "fullscreen": True,
                   "visible": True, "lighting_ok": True, **checks()}
        return key, "/v1/sessions/" + key, headers, browser

    @unittest.skipUnless(os.getenv("REDIS_URL"), "Set REDIS_URL for the Redis integration test")
    def test_public_cache_and_report_revision(self):
        from api import cache
        self.assertEqual(cache.status(), "ready")
        def run(code, adapter, cases, language):
            return [{**case, "actual": case["expected"], "error": None, "passed": True} for case in cases]
        self.apply_ai(TEMPLATES[0]["reference"])
        with patch.object(runner, "evaluate", side_effect=run) as evaluate:
            for _ in range(2):
                response = self.client.post(self.sid + "/run", headers=self.headers)
                self.assertEqual(response.status_code, 200)
            self.assertEqual(evaluate.call_count, 1)
            self.assertEqual(response.json()["published_runs"][-1]["label"], "Public tests reused")
            self.apply_ai(TEMPLATES[0]["reference"], "Return the computed delay, keeping zero for overdue retries.")
            self.assertEqual(self.client.post(self.sid + "/run", headers=self.headers).status_code, 200)
            self.assertEqual(evaluate.call_count, 2)
            with patch.object(grading, "laya_scores", return_value=({}, "unavailable")):
                result = self.client.post(self.sid + "/submit?final=true", headers=self.headers)
                self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(evaluate.call_count, 3)
            self.assertTrue(any(case["hidden"] for case in evaluate.call_args.args[2]))
        admin = {"X-Workspace-Key": "local-integration-test"}
        path = "/v1/evaluation"
        first = self.client.get(path, headers=admin).json()
        with patch("api.main.summary", side_effect=AssertionError("cache missed")):
            self.assertEqual(self.client.get(path, headers=admin).json(), first)
            self.assertEqual(self.client.get(path).status_code, 403)
        sid = self.sid.rsplit("/", 1)[-1]
        record = store.get("sessions", sid)
        record["candidate"] = "Updated candidate"
        store.save_session(record)
        fresh = self.client.get(path, headers=admin).json()
        self.assertEqual(next(r["candidate"] for r in fresh if r["id"] == sid), "Updated candidate")

    def test_public_run_replay_and_stale_revision(self):
        record = self.client.get(self.sid, headers=self.headers).json()
        payload = {"request_id": str(uuid.uuid4()), "revision_id": record["revisions"][-1]["id"], "stage": "build"}
        def send(body):
            return self.client.post(self.sid + "/run", headers=self.headers, json=body)
        with patch.object(runner, "evaluate", return_value=[]) as execute:
            self.assertEqual(send(payload).status_code, 200)
            self.assertEqual(len(send(payload).json()["published_runs"]), 1)
            self.assertEqual(send(dict(payload, request_id=str(uuid.uuid4()), revision_id="old")).status_code, 409)
            execute.assert_called_once()

    def test_practice_boundary_is_server_selected(self):
        with patch.dict(os.environ, PROOFLOOP_PROCTORING="1"):
            sample = self.client.post("/v1/challenges/retry-scheduler/join",
                                      json={"candidate": "Solo", "practice": False}).json()["session"]
            self.assertTrue(sample["practice"])
            self.assertEqual(sample["stage"], "build")
            self.assertNotIn("proctor", sample)
            self.assertEqual(initial(TEMPLATES[0], "Assigned")["stage"], "setup")

    def test_proctor_check_gates_candidate_actions_and_sets_timer_at_start(self):
        key, path, headers, browser = self.proctored_attempt()
        initial_view = self.client.get(path, headers=headers).json()
        self.assertEqual(initial_view["stage"], "setup")
        self.assertEqual(initial_view["code"], "")
        self.assertEqual(initial_view["challenge"]["cases"], [])
        self.assertEqual(store.due_assessments("deadline", time.time() + 86400), [self.sid.rsplit("/", 1)[-1]])
        denied = self.client.post(path + "/run", headers=headers)
        self.assertEqual(denied.status_code, 423)
        for field in ("camera", "fullscreen", "visible", "lighting_ok", "consent", "mic_ok", "mic_live", "screen_shared", "vision_ok", "extensions_checked", "single_display", "room_checked"):
            denied = self.client.post(path + "/proctor/ready", headers=headers, json={**browser, field: False})
            self.assertEqual(denied.status_code, 422)
        started = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
        self.assertEqual(started["session"]["stage"], "build")
        self.assertEqual(started["session"]["deadline"] - started["session"]["started"], 1200)
        self.assertGreater(started["session"]["started"], initial_view["started"])
        self.assertIn(key, store.due_assessments("deadline", time.time() + 86400))
        self.assertNotIn("secret", started["session"]["proctor"])
        self.assertEqual(self.client.put(path + "/draft", headers=headers, json={}).status_code, 423)
        auth = {**headers, "X-ProofLoop-Proctor": started["pass"]}
        self.assertEqual(self.client.put(path + "/draft", headers=auth, json={}).status_code, 200)
        self.assertEqual(self.client.post(path + "/proctor/heartbeat", headers=auth, json=browser).status_code, 200)
        self.assertEqual(self.client.post(path + "/proctor/heartbeat", headers=auth, json={**browser, "camera": False}).status_code, 423)

    def start_monitored(self):
        key, path, headers, browser = self.proctored_attempt()
        started = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
        return key, path, headers, browser, {**headers, "X-ProofLoop-Proctor": started["pass"]}, started

    def report(self, path, auth, kind, at, **extra):
        incident = {"id": str(uuid.uuid4()), "kind": kind, **extra}
        with patch("time.time", return_value=at):
            return incident, self.client.post(path + "/proctor/incident", headers=auth, json=incident).json()["session"]

    def test_sixth_violation_terminates_and_camera_still_is_private(self):
        key, path, headers, browser, auth, started = self.start_monitored()
        photo = base64.b64encode(b"\xff\xd8\xff\xe0\x00\x02\xff\xd9").decode()
        now = time.time()
        for index in range(6):
            incident, flagged = self.report(path, auth, "window_left", now + index * 10, image=photo)
            replay = self.client.post(path + "/proctor/incident", headers=auth, json=incident).json()["session"]
            self.assertEqual(flagged["proctor"]["flags"], index + 1)
            self.assertEqual(flagged["proctor"]["flags"], replay["proctor"]["flags"])
            if index < 5:
                self.assertEqual(flagged["proctor"]["state"], "paused")
                self.assertEqual(flagged["proctor"]["warnings_left"], 4 - index)
                self.assertEqual(self.client.post(path + "/run", headers=auth).status_code, 423)
                resumed = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
                self.assertEqual(resumed["session"]["deadline"], started["session"]["deadline"])
                auth["X-ProofLoop-Proctor"] = resumed["pass"]
        self.assertEqual(flagged["stage"], "disqualified")
        self.assertEqual(flagged["completion_reason"], "integrity_limit")
        self.assertNotIn(key, store.due_assessments("deadline", time.time() + 86400))
        self.assertNotIn("pass", self.client.post(path + "/proctor/ready", headers=headers, json=browser).json())
        self.assertEqual(self.client.post(path + "/run", headers=auth).status_code, 409)
        review_path = "/v1/evaluation/" + key
        image_path = review_path + "/incidents/" + incident["id"] + "/image"
        self.assertEqual(self.client.get(image_path, headers=headers).status_code, 403)
        evaluator = {"X-Workspace-Key": "local-integration-test"}
        review = self.client.get(review_path, headers=evaluator).json()
        self.assertIn("violation 6 after 5 warnings", review["proctor"]["reason"])
        self.assertTrue(any(row.get("termination") for row in review["events"]))
        response = self.client.get(image_path, headers=evaluator)
        self.assertEqual(response.content, base64.b64decode(photo))
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        store.purge_incident_images(time.time() + (proctoring.IMAGE_RETENTION_DAYS + 1) * 86400)
        self.assertEqual(self.client.get(image_path, headers=evaluator).status_code, 404)

    def test_phone_during_assessment_counts_without_pausing(self):
        key, path, headers, browser, auth, _ = self.start_monitored()
        now = time.time()
        _, first = self.report(path, auth, "phone_visible", now, observed_at=int(now * 1000) - 400, confidence=0.81)
        self.assertEqual((first["proctor"]["flags"], first["proctor"]["state"]), (1, "active"))
        self.assertTrue(first["proctor"]["last_incident"]["counted"])
        self.assertEqual(first["proctor"]["last_incident"]["warning"], 1)
        _, burst = self.report(path, auth, "phone_visible", now + 2)
        self.assertEqual(burst["proctor"]["flags"], 1, "One episode must not add several warnings")
        _, again = self.report(path, auth, "phone_visible", now + 12)
        self.assertEqual(again["proctor"]["flags"], 2, "A new phone episode adds a warning")
        review = self.client.get("/v1/evaluation/" + key, headers={"X-Workspace-Key": "local-integration-test"}).json()
        phone = [row for row in review["events"] if row.get("incident_kind") == "phone_visible"]
        self.assertEqual(len(phone), 2)
        self.assertAlmostEqual(phone[0]["observed_at"], now - 0.4, places=2)
        self.assertEqual(phone[0]["confidence"], 0.81)

    def test_counted_and_review_only_signals(self):
        key, path, headers, browser, auth, _ = self.start_monitored()
        now = time.time()
        review_only = ("material_visible", "head_turned", "devtools_shortcut", "typing_burst", "lighting",
                       "background", "background_noise", "clipboard", "connection_lost")
        for index, kind in enumerate(review_only):
            extra = {"characters": 80, "milliseconds": 500} if kind == "typing_burst" else {}
            _, result = self.report(path, auth, kind, now + index, **extra)
            self.assertEqual(result["proctor"]["flags"], 0, kind)
            self.assertFalse(result["proctor"]["last_incident"]["counted"], kind)
        counted = ("multiple_faces", "face_missing", "text_insert")
        for index, kind in enumerate(counted, 1):
            _, result = self.report(path, auth, kind, now + 20 + index)
            self.assertEqual(result["proctor"]["flags"], index, kind)
            self.assertEqual(result["proctor"]["state"], "active", kind)
        for index, kind in enumerate(("camera_lost", "mic_lost"), 4):
            _, result = self.report(path, auth, kind, now + 40 + index)
            self.assertEqual((result["proctor"]["flags"], result["proctor"]["state"]), (index, "paused"), kind)
            resumed = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
            auth["X-ProofLoop-Proctor"] = resumed["pass"]
        # The sixth counted violation ends the attempt instead of pausing it.
        _, result = self.report(path, auth, "screen_share_lost", now + 50)
        self.assertEqual((result["proctor"]["flags"], result["stage"]), (6, "disqualified"))

    def test_assessment_cannot_start_in_a_second_session(self):
        key, path, headers, browser, auth, _ = self.start_monitored()
        other = {**browser, "client": str(uuid.uuid4())}
        blocked = self.client.post(path + "/proctor/ready", headers=headers, json=other)
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("already open", blocked.json()["detail"])
        state = self.client.get(path, headers=headers).json()["proctor"]
        self.assertEqual((state["flags"], state["state"]), (1, "active"))
        self.assertEqual(state["last_incident"]["kind"], "duplicate_session")
        self.assertEqual(self.client.post(path + "/proctor/heartbeat", headers=auth, json=browser).status_code, 200)
        self.assertEqual(self.client.post(path + "/proctor/heartbeat", headers=auth, json=other).status_code, 423)
        # After the first browser goes silent, a new session may recover the attempt.
        with patch("time.time", return_value=time.time() + proctoring.PRESENCE_STALE + 1):
            moved = self.client.post(path + "/proctor/ready", headers=headers, json=other)
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertIn("pass", moved.json())
        self.assertEqual(self.client.post(path + "/proctor/heartbeat", headers=auth, json=browser).status_code, 423)
        review = self.client.get("/v1/evaluation/" + key, headers={"X-Workspace-Key": "local-integration-test"}).json()
        self.assertTrue(any("new browser session" in row["type"] for row in review["events"]))

    def test_rejected_setup_does_not_lock_the_attempt_to_that_browser(self):
        _, path, headers, browser = self.proctored_attempt()
        rejected = self.client.post(path + "/proctor/ready", headers=headers, json={**browser, "desk": browser["room"]})
        self.assertEqual(rejected.status_code, 422)
        other = {**browser, "client": str(uuid.uuid4())}
        started = self.client.post(path + "/proctor/ready", headers=headers, json=other)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()["session"]["proctor"]["flags"], 0)

    def test_reopening_a_closed_tab_resumes_without_extra_warnings(self):
        _, path, headers, browser, auth, _ = self.start_monitored()
        # Closing the tab reports that the page was hidden, which pauses the attempt.
        _, paused = self.report(path, auth, "tab_hidden", time.time())
        self.assertEqual((paused["proctor"]["state"], paused["proctor"]["flags"]), ("paused", 1))
        reopened = {**browser, "client": str(uuid.uuid4())}
        resumed = self.client.post(path + "/proctor/ready", headers=headers, json=reopened)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertIn("pass", resumed.json())
        self.assertEqual(resumed.json()["session"]["proctor"]["flags"], 1)

    def test_retrying_a_second_session_counts_once(self):
        _, path, headers, browser, _, _ = self.start_monitored()
        other = {**browser, "client": str(uuid.uuid4())}
        start = time.time()
        for attempt in range(5):
            with patch("time.time", return_value=start + attempt * 9):
                self.assertEqual(self.client.post(path + "/proctor/ready", headers=headers, json=other).status_code, 409)
        state = self.client.get(path, headers=headers).json()["proctor"]
        self.assertEqual((state["flags"], state["state"], self.sid and state["last_incident"]["kind"]),
                         (1, "active", "duplicate_session"))

    def test_image_backlog_asks_the_candidate_to_retry(self):
        _, path, headers, browser = self.proctored_attempt()
        with patch.object(proctoring, "offload", side_effect=proctoring.ImageBusy()):
            busy = self.client.post(path + "/proctor/ready", headers=headers, json=browser)
        self.assertEqual(busy.status_code, 503)
        self.assertEqual(busy.headers["retry-after"], "5")
        self.assertEqual(self.client.post(path + "/proctor/ready", headers=headers, json=browser).status_code, 200)

    def test_setup_requires_screen_share_live_mic_and_identity(self):
        _, path, headers, browser = self.proctored_attempt()
        for field in ("mic_live", "screen_shared"):
            self.assertEqual(self.client.post(path + "/proctor/ready", headers=headers,
                                              json={**browser, field: False}).status_code, 422, field)
        for field in ("selfie", "id_photo"):
            self.assertEqual(self.client.post(path + "/proctor/ready", headers=headers,
                                              json={**browser, field: ""}).status_code, 422, field)
        started = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
        self.assertEqual(started["session"]["stage"], "build")

    def test_access_controls_and_provider_errors(self):
        self.assertEqual(self.client.get(self.sid).status_code, 404)
        self.assertEqual(self.client.get("/v1/evaluation").status_code, 403)
        public = self.client.get("/v1/challenges").json()[0]
        self.assertNotIn("reference", public)
        self.assertNotIn("regression", public)
        self.assertTrue(all(case["id"] not in {"case-5", "case-6", "case-7", "case-8"} for case in public["cases"]))
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            response = self.client.post(self.sid + "/prompt", headers=self.headers,
                                        json={"prompt": "Return zero when a retry is due.", "request_id": "no-key"})
        self.assertEqual(response.status_code, 502)
        self.assertIn("Groq API key", response.json()["detail"])
        record = self.client.get(self.sid, headers=self.headers).json()
        self.assertFalse(record["busy"])
        self.assertEqual(record["used"], 0)
        self.assertNotIn("token_metrics", record)
        self.assertNotIn("compaction", record)
        quote = self.client.post(self.sid + "/estimate", headers=self.headers, json={"prompt": "Return zero when a retry is due."}).json()
        self.assertEqual(set(quote["context"]), {"compact"})

    def test_underspecified_requests_are_rejected_before_provider_use(self):
        with patch.object(intelligence, "generate") as generate:
            for text in ("Solve the problem.", "Write the solution. Use Python 3.", "Return the complete solution when ready.",
                         TEMPLATES[0]["description"]):
                reply = self.client.post(self.sid + "/prompt", headers=self.headers, json={"prompt": text})
                self.assertEqual(reply.status_code, 422, reply.text)
            generate.assert_not_called()
        current = self.client.get(self.sid, headers=self.headers).json()
        self.assertEqual((current["turns"], current["used"]), ([], 0))
        self.assertTrue(any(event["type"] == "Prompt needs more detail" for event in current["events"]))

    def test_expiry_during_regression_reproduction_preserves_the_build(self):
        record = initial(TEMPLATES[0], "Regression timing")
        revision_id = record["revisions"][-1]["id"]

        def evaluate(_source, _adapter, cases, _language):
            reproduction = len(cases) != len(record["challenge"]["cases"])
            if reproduction:
                record["deadline"] = time.time() - 1
            return [{**case, "passed": not reproduction, "actual": case["expected"], "error": None} for case in cases]

        with patch.object(runner, "evaluate", side_effect=evaluate):
            grade_submission(record, final=False)
        self.assertEqual((record["stage"], record["completion_reason"]), ("expired", "time_limit"))
        self.assertEqual(record["build_revision"], revision_id)
        self.assertEqual(len(record["revisions"]), 1)
        self.assertFalse(record["debug_results"])

    def test_laya_only_checks_partial_credit_and_cannot_inflate_scores(self):
        record = {"challenge": TEMPLATES[0], "events": [], "turns": [
            {"stage": "build", "prompt": "Return the delay because the contest needs knowledge."}]}
        suggestion = {"contract": dict(level=2, confidence=0.99, review=False)}
        with patch.object(grading, "laya_scores", return_value=(suggestion, "laya")) as model:
            rows, status = grading.rubric_score(record)
        self.assertEqual([row["id"] for row in model.call_args.args[0]["rubric"]], ["contract"])
        self.assertEqual(sum(r["points"] for r in rows), 5)
        self.assertEqual(status, "inconclusive")
        self.assertFalse(grading.review_required(dict(record, graded_rubric=rows, rubric_job={"attempts": 1})))

    def test_deferred_prompt_review_preserves_deadline_and_human_scores(self):
        key = self.sid.rsplit("/", 1)[-1]
        self.apply_ai(TEMPLATES[0]["reference"], "Return zero for negative delays and preserve the remaining delay.")
        record = store.get("sessions", key)
        record["deadline"] = time.time() - 1
        store.save_session(record)
        def evaluate(source, adapter, cases, language):
            return [{**case, "actual": case["expected"], "error": None, "passed": True} for case in cases]
        with patch.dict(os.environ, PROOFLOOP_ASSESSMENT_WORKER="external"), patch.object(
                runner, "evaluate", side_effect=evaluate), patch.object(
                grading, "laya_scores", return_value=({}, "review-required")) as model:
            process_due_assessments("deadline")
            process_due_assessments("submission")
            model.assert_not_called()
            saved = store.get("sessions", key)
            self.assertEqual(saved["laya_status"], "queued")
            self.assertEqual(saved["ended_at"], record["deadline"])
            saved["graded_rubric"][0].update(points=10, source="Evaluator", review=False)
            store.save_session(saved)
            self.assertEqual(process_due_assessments("rubric"), 1)
            self.assertEqual(process_due_assessments("rubric"), 0)
            model.assert_called_once()
            checked = store.get("sessions", key)
            self.assertEqual(checked["graded_rubric"][0]["source"], "Evaluator")
            self.assertEqual(checked["graded_rubric"][0]["points"], 10)
            self.assertFalse(grading.review_required(checked))
            self.assertNotIn("rubric_job", checked)

    def test_deadline_uses_the_applied_revision_with_no_candidate_poll(self):
        key = self.sid.rsplit("/", 1)[-1]
        applied = self.apply_ai(TEMPLATES[0]["reference"])
        record = store.get("sessions", key)
        record["deadline"] = time.time() - 1
        store.save_session(record)

        def evaluate(source, adapter, cases, language):
            self.assertEqual(source, applied["code"])
            return [{**case, "actual": case["expected"], "error": None, "passed": True} for case in cases]

        with patch.object(runner, "evaluate", side_effect=evaluate) as runs, patch.object(grading, "laya_scores", return_value=({}, "review-required")):
            self.assertEqual(process_due_assessments("deadline"), 1)
            self.assertEqual(process_due_assessments("submission"), 1)
            self.assertEqual(process_due_assessments("submission"), 0)
            runs.assert_called_once()
        closed = self.client.get(self.sid, headers=self.headers).json()
        self.assertEqual((closed["stage"], closed["completion_reason"], closed["score"]["build"]), ("expired", "time_limit", 30))
        self.assertEqual(closed["ended_at"], record["deadline"])
        self.assertEqual(closed["checkpoints"]["build"], applied["revisions"][-1]["id"])
        self.assertEqual(len(closed["revisions"]), 2)
        self.assertNotIn("build_results", closed)
        self.assertEqual(self.client.post(self.sid + "/run", headers=self.headers).status_code, 409)
        self.assertEqual(self.client.get("/v1/evaluation/" + key).status_code, 403)
        auth = {"X-Workspace-Key": "local-integration-test"}
        review = self.client.get("/v1/evaluation/" + key, headers=auth).json()
        self.assertEqual(review["score"], closed["score"])
        self.assertTrue(any(row["hidden"] for row in review["build_results"]))
        self.assertEqual(sum(event["type"] == "Deadline submission saved" for event in review["events"]), 1)

    def test_deadline_runner_failure_can_be_retried_by_evaluator(self):
        key = self.sid.rsplit("/", 1)[-1]
        applied = self.apply_ai(TEMPLATES[0]["reference"])
        record = store.get("sessions", key)
        record["deadline"] = time.time() - 1
        store.save_session(record)
        process_due_assessments("deadline")
        with patch.object(runner, "evaluate", side_effect=runner.RunnerError("runner unavailable")):
            process_due_assessments("submission")
            record = store.get("sessions", key)
            self.assertEqual(record["operation"]["attempts"], 1)
            record["operation"]["until"] = 0
            store.save_session(record)
            process_due_assessments("submission")
        closed = self.client.get(self.sid, headers=self.headers).json()
        self.assertEqual(closed["stage"], "expired")
        self.assertTrue(closed["evaluation_error"])
        retry = "/v1/evaluation/" + key + "/retry"
        self.assertEqual(self.client.post(retry).status_code, 403)
        with patch.object(runner, "evaluate", side_effect=lambda _code, _adapter, cases, _lang: [
            {**case, "actual": case["expected"], "error": None, "passed": True} for case in cases
        ]), patch.object(grading, "laya_scores", return_value=({}, "review-required")):
            auth = {"X-Workspace-Key": "local-integration-test"}
            self.assertEqual(self.client.post(retry, headers=auth).status_code, 200)
        reviewed = self.client.get(self.sid, headers=self.headers).json()
        self.assertIsNone(reviewed["evaluation_error"])
        self.assertEqual(reviewed["checkpoints"]["build"], applied["revisions"][-1]["id"])

    def test_practice_ignores_integrity_receipts(self):
        response = self.client.post(self.sid + "/integrity", headers=self.headers, json={"type": "Tab switched"})
        self.assertEqual(response.status_code, 204)
        current = self.client.get(self.sid, headers=self.headers).json()
        self.assertNotIn("Tab switched", {item["type"] for item in current["events"]})

    def test_integrity_receipts_are_idempotent_during_grading(self):
        key, path, headers, browser = self.proctored_attempt()
        started = self.client.post(path + "/proctor/ready", headers=headers, json=browser)
        self.assertEqual(started.status_code, 200)
        headers["X-ProofLoop-Proctor"] = started.json()["pass"]
        record = store.get("sessions", key)
        record["operation"] = {"id": "running", "kind": "run", "until": time.time() + 30}
        store.save_session(record)
        event = {"type": "Tab switched", "id": str(uuid.uuid4()), "observed_at": time.time()}
        for _ in range(2):
            self.assertEqual(self.client.post(path + "/integrity", headers=headers, json=event).status_code, 204)
        current = self.client.get(path, headers=headers).json()
        self.assertEqual(len([row for row in current["events"] if row["type"] == "Tab switched"]), 1)
        self.assertEqual(current["session_revision"], record["_revision"])

    def test_adaptive_compaction_preserves_full_evidence(self):
        record = initial(TEMPLATES[0], "Integration")
        for index in range(7):
            record["turns"].append({"id": str(index), "prompt": f"Preserve requirement {index}. " + "repeat " * 600,
                                    "message": "Implemented", "code": "# repeated source\n" * 200, "evidence": []})
        prompt = "Return 0 for the exact deadline."
        messages, receipt, checkpoint = intelligence.context(record, prompt, [])
        self.assertEqual(checkpoint["through"], 5)
        self.assertLess(receipt["compact"], receipt["full"])
        self.assertEqual(receipt["folded"], 5)
        self.assertEqual(len(record["turns"]), 7)
        self.assertIn(prompt, messages[-1]["content"])

    def test_provider_budget_and_counterfactual_are_separate(self):
        record = initial(TEMPLATES[0], "Token accounting")
        _, comparison, _ = intelligence.context(record, "Implement solve.", [])
        record["turns"] = [{"model": intelligence.MODEL, "stage": "debug",
                            "usage": {"input": comparison["compact"] + 100, "output": 260, "cached": 50},
                            "context": {**comparison, "full": comparison["compact"] + 90, "saved": 90}}]
        measured = grading.token_metrics(record)
        self.assertEqual(measured["total"], comparison["compact"] + 100 + 260)
        self.assertEqual(measured["estimated_full_history_total"], measured["total"] + 90)
        self.assertEqual(measured["cache_hits"], 50)
        quote = intelligence.budget_quote(record, comparison, measured["total"])
        self.assertGreaterEqual(quote["input_reserve"], comparison["compact"] + 132)
        self.assertLessEqual(quote["input_reserve"] + quote["completion_cap"], quote["remaining"])
        self.assertFalse(intelligence.budget_quote(record, comparison, record["challenge"]["budget"])["can_send"])

    def test_submission_recovers_a_saved_revision_and_protects_the_finish(self):
        key = self.sid.rsplit("/", 1)[-1]
        code = TEMPLATES[0]["reference"]
        build = self.apply_ai(code)
        draft = {"revision_id": build["revisions"][-1]["id"], "stage": "build", "request_id": str(uuid.uuid4())}
        adapter = runner.initial_adapter("python")

        def evaluate(source, repair, cases, language):
            self.assertEqual(source, code)
            return [{**case, "actual": case["expected"], "error": None, "passed": repair == adapter} for case in cases]

        with patch("api.main.schedule_submission"):
            waiting = self.client.post(self.sid + "/submit", headers=self.headers, json=draft).json()
        self.assertTrue(waiting["busy"])
        self.assertEqual(waiting["code"], code)
        self.assertEqual(waiting["submission"], {"id": draft["request_id"], "state": "working", "waiting": True})

        saved = store.get("sessions", key)
        saved["operation"].update(worker="former-worker", until=time.time() - 1, attempts=1)
        self.assertTrue(store.save_session(saved))
        with (
            patch.object(runner, "evaluate", side_effect=evaluate) as runner_call,
            patch.object(grading, "laya_scores", return_value=({}, "review-required")),
        ):
            self.assertEqual(self.client.get(self.sid, headers=self.headers).status_code, 200)
            debug = self.client.get(self.sid, headers=self.headers).json()
            self.assertEqual((debug["stage"], debug["score"]["build"]), ("debug", 30))
            self.assertEqual(debug["submission"]["state"], "done")
            self.assertEqual(runner_call.call_count, 2)
            stale = self.client.put(self.sid + "/draft", headers=self.headers,
                                    json={"code": code, "adapter": adapter, "stage": "build"})
            self.assertEqual(stale.status_code, 409)
            repeated = self.client.post(self.sid + "/submit", headers=self.headers, json=draft)
            self.assertEqual(repeated.json()["stage"], "debug")
            self.assertEqual(runner_call.call_count, 2)

            forged = {"adapter": adapter, "stage": "debug", "request_id": str(uuid.uuid4())}
            denied = self.client.post(self.sid + "/submit?final=true", headers=self.headers, json=forged)
            self.assertEqual(denied.status_code, 409)
            self.assertIn("read-only", denied.json()["detail"])
            applied = self.apply_ai(adapter, "The adapter returns None instead of zero. Preserve zero when it receives that result.")
            repair = {"revision_id": applied["revisions"][-1]["id"], "stage": "debug", "request_id": str(uuid.uuid4())}
            with patch("api.main.schedule_submission"):
                waiting = self.client.post(self.sid + "/submit?final=true", headers=self.headers, json=repair).json()
            self.assertEqual(waiting["code"], code)
            self.assertEqual(waiting["adapter"], adapter)
            saved = store.get("sessions", key)
            saved["deadline"] = time.time() - 1
            self.assertTrue(store.save_session(saved))
            self.client.get(self.sid, headers=self.headers)
            done = self.client.get(self.sid, headers=self.headers).json()
            self.assertEqual((done["stage"], done["score"]["debug"]), ("complete", 20))
            self.assertEqual(done["submission"], {"id": repair["request_id"], "state": "done"})
            self.assertFalse(done["busy"])
            self.assertEqual(sum(event["type"] == "Assessment completed" for event in done["events"]), 1)

    def test_candidate_code_can_only_change_by_applying_a_proposal(self):
        initial_view = self.client.get(self.sid, headers=self.headers).json()
        forged = {"code": TEMPLATES[0]["reference"], "stage": "build"}
        for response in (
            self.client.put(self.sid + "/draft", headers=self.headers, json=forged),
            self.client.post(self.sid + "/submit", headers=self.headers,
                             json={**forged, "request_id": str(uuid.uuid4())}),
        ):
            self.assertEqual(response.status_code, 409)
            self.assertIn("read-only", response.json()["detail"])
        quote = lambda data: self.client.post(self.sid + "/estimate", headers=self.headers, json=data).json()
        self.assertEqual(quote({"prompt": "Implement this."}), quote({**forged, "prompt": "Implement this."}))
        applied = self.apply_ai(forged["code"])
        stale = self.client.post(self.sid + "/submit", headers=self.headers,
                                 json={"revision_id": initial_view["revisions"][-1]["id"],
                                       "stage": "build", "request_id": str(uuid.uuid4())})
        self.assertEqual(stale.status_code, 409)
        current = self.client.get(self.sid, headers=self.headers).json()
        self.assertEqual(current["code"], applied["code"])
        self.assertEqual([item["source"] for item in current["revisions"]], ["starter", "AI proposal"])
        self.assertFalse(current["busy"])

    def test_runner_failure_retries_then_unlocks_with_the_submitted_code(self):
        key = self.sid.rsplit("/", 1)[-1]
        applied = self.apply_ai("def solve(*args): return None")
        payload = {"revision_id": applied["revisions"][-1]["id"], "stage": "build", "request_id": str(uuid.uuid4())}
        with patch.object(runner, "evaluate", side_effect=runner.RunnerError("test runner offline")) as failed:
            accepted = self.client.post(self.sid + "/submit?final=true", headers=self.headers, json=payload).json()
            self.assertTrue(accepted["busy"])
            queued = store.get("sessions", key)
            self.assertEqual(queued["operation"]["attempts"], 1)
            queued["operation"]["until"] = 0
            self.assertTrue(store.save_session(queued))
            self.client.get(self.sid, headers=self.headers)
            status = self.client.get(self.sid, headers=self.headers).json()
            self.assertFalse(status["busy"])
            self.assertEqual(status["stage"], "build")
            self.assertEqual(status["submission"]["state"], "failed")
            self.assertEqual(status["code"], applied["code"])
            self.assertEqual(failed.call_count, 2)

    @unittest.skipUnless(os.getenv("TEST_DOCKER") == "1", "Enable integration runner with TEST_DOCKER=1")
    def test_real_build_debug_export_and_review(self):
        code = TEMPLATES[0]["reference"]
        bad = "def solve(retry_at, now, attempts_remaining):\n    return None"
        client = self.client
        post = lambda action: client.post(self.sid + action, headers=self.headers)
        self.apply_ai(bad)
        failed = post("/run").json()
        self.assertLess(failed["published_runs"][-1]["counts"]["passed"], 4)
        self.apply_ai(code, "Normalize negative delays to a nonnegative value.")
        injected = post("/submit").json()
        self.assertEqual(injected["stage"], "debug")
        self.assertEqual(injected["score"]["build"], 30)
        self.assertLess(injected["published_runs"][-1]["counts"]["passed"], 4)
        self.assertEqual(client.get(self.sid, headers=self.headers).json()["code"], code)
        failure_id = next(row["id"] for row in injected["published_runs"][-1]["cases"] if not row["passed"])
        payload = {"prompt": "The Due now test failed: actual None instead of expected 0. Change only the adapter and preserve exhausted retries.",
                   "evidence_id": failure_id, "request_id": "repair"}
        with patch.object(intelligence, "generate", return_value=("Preserve zero.", runner.initial_adapter("python"), {"input": 420, "output": 80, "cached": 10})) as generator:
            repaired = client.post(self.sid + "/prompt", headers=self.headers, json=payload)
            self.assertEqual(repaired.status_code, 200, repaired.text)
            turn = repaired.json()["turns"][-1]
            self.assertEqual(turn["stage"], "debug")
            self.assertNotIn("context", turn)
            self.assertEqual(turn["usage"], {"input": 420, "output": 80})
            self.assertEqual(turn["evidence"][0]["run_id"], injected["published_runs"][-1]["id"])
            self.assertEqual(repaired.json()["used"], 800)
            self.assertEqual(client.post(self.sid + "/prompt", headers=self.headers, json=payload).json()["used"], 800)
            generator.assert_called_once()
            self.assertIn('"editable_file": "adapter"', generator.call_args.args[0][-1]["content"])
        applied = post("/apply/" + turn["id"])
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(applied.json()["code"], code)
        with patch.object(grading, "laya_scores", return_value=({}, "review-required")):
            complete = post("/submit").json()
        self.assertEqual(complete["stage"], "complete")
        self.assertEqual(complete["score"]["debug"], 20)
        self.assertEqual(sum(event["type"] == "Regression injected" for event in complete["events"]), 1)
        self.assertNotIn("debug_results", complete)
        auth = {"X-Workspace-Key": "local-integration-test"}
        reviewer = client.get("/v1/evaluation/" + complete["id"], headers=auth).json()
        self.assertIn("saved", reviewer["turns"][-1]["context"])
        self.assertEqual(reviewer["token_metrics"]["cache_hits"], 10)
        edited = client.put("/v1/evaluation/" + complete["id"] + "/rubric/contract", headers=auth,
                            json={"level": 1, "reason": "The evaluator observed partial evidence."}).json()
        # The initial prompt names negative delays without specifying a concrete example result.
        self.assertEqual({r["id"]: r["points"] for r in complete["score"]["rubric"]},
                         dict(contract=0, constraints=0, examples=5, verification=0, evidence=5, focus=5))
        self.assertEqual(complete["score"]["total"], 65)
        self.assertEqual(edited["score"]["total"], 70)
        self.assertEqual(edited["score"]["rubric"][0]["original"]["points"], 0)
        response = client.get("/v1/evaluation/export.xlsx", headers=auth)
        workbook = load_workbook(io.BytesIO(response.content))
        self.assertEqual(workbook.sheetnames, ["Scorecards", "Token analytics", "Rubric evidence"])
        self.assertEqual(workbook["Scorecards"]["H2"].value, 70)
        self.assertEqual(workbook["Token analytics"]["K4"].value, "debug")
        self.assertEqual(workbook["Rubric evidence"]["N6"].value, "Due now")

    @unittest.skipUnless(os.getenv("TEST_DOCKER") == "1", "Enable integration runner with TEST_DOCKER=1")
    def test_javascript_runner(self):
        rows = runner.evaluate("function solve(a, b) { return a + b; }", runner.initial_adapter("javascript"),
                               [{"id": "sum", "name": "Sum", "args": [4, 7], "expected": 11}], "javascript")
        self.assertTrue(rows[0]["passed"], rows)
        rows = runner.evaluate("function solve(a, b) { return a + b; }",
                               "function solve() { return 0; }\nfunction postprocess(result) { return result; }",
                               [{"id": "sum", "name": "Sum", "args": [4, 7], "expected": 11}], "javascript")
        self.assertTrue(rows[0]["passed"], rows)

    def test_setup_and_clip_review(self):
        key, path, headers, browser = self.proctored_attempt()
        for bad in ({"room": "invalid"}, {"desk": browser["room"]}, {"desk": ""}):
            self.assertEqual(self.client.post(path + "/proctor/ready", headers=headers, json={**browser, **bad}).status_code, 422)
        start = self.client.post(path + "/proctor/ready", headers=headers, json=browser).json()
        self.assertNotIn(browser["room"], str(start))
        auth = {**headers, "X-ProofLoop-Proctor": start["pass"]}
        uid = str(uuid.uuid4())
        frames = [photo(flip, (240, 180)) for flip in (False, True)]
        self.assertEqual(self.client.post(path + "/proctor/incident", headers=auth,
                         json=dict(id=uid, kind="phone_visible", frames=frames)).status_code, 200)
        review = "/v1/evaluation/" + key
        clip = review + "/incidents/" + uid + "/clip"
        self.assertEqual(self.client.get(clip, headers=auth).status_code, 403)
        staff = {"X-Workspace-Key": "local-integration-test"}
        events = self.client.get(review, headers=staff).json()["events"]
        self.assertEqual(sum(bool(e.get("setup_photo")) for e in events), 4)
        self.assertEqual(sum(bool(e.get("identity")) for e in events), 2)
        self.assertTrue(any(e.get("has_clip") for e in events))
        from PIL import Image
        result = self.client.get(clip, headers=staff)
        self.assertEqual(result.headers["cache-control"], "private, no-store")
        self.assertEqual(Image.open(io.BytesIO(result.content)).n_frames, 2)
        store.purge_incident_images(time.time() + 31 * 86400)
        self.assertEqual(self.client.get(clip, headers=staff).status_code, 404)
