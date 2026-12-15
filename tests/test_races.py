import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from pydantic import ValidationError

from api import accounts, circuit_coach, circuit_management, intelligence, races, store
from api.circuit_bank import BANK
from api.main import app


def questions_for(level):
    return {q["task"]: q for group in BANK[level] for q in group}


class RaceTests(unittest.TestCase):
    def login_as(self, client, role):
        from api.provision_admin import issue_admin_invitation
        def signup(name, token=""):
            return client.post("/v1/account/signup", json={"name": "Test user", "email": name+"@example.test",
                               "password": "race-test-password", "invitation": token})
        if role == "admin":
            token, _, _ = issue_admin_invitation("admin@example.test", workspace="Racers")
        elif role == "evaluator":
            token = client.post("/v1/team/invitations", json={"email": "evaluator@example.test"}).json()["token"]
        else:
            token = ""
        response = signup(role, token)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["role"], role)

    def test_solo_questions_teach_three_distinct_skills(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(store, SQLITE_PATH=Path(folder) / "race.sqlite", DATABASE_URL=""),
            TestClient(app) as client,
        ):
            for route in ("/time", "/tutorial"):
                self.assertEqual(client.get("/v1/races" + route).status_code, 401)
            for role in ("admin", "evaluator"):
                self.login_as(client, role)
                self.assertEqual(client.get("/v1/races/tutorial").status_code, 403)
                self.assertEqual(client.post("/v1/races", json={"name": "Invalid access", "car": "rally"}).status_code, 403)
            self.login_as(client, "candidate")
            tutorial = client.get("/v1/races/tutorial").json()
            self.assertEqual(len(tutorial), 3)
            self.assertEqual(len({gate["skill"] for gate in tutorial}), len(tutorial))
            for gate in tutorial:
                self.assertEqual(sorted(option["points"] for option in gate["choices"]), [0, 10, 20])
                self.assertTrue(all(option["feedback"] for option in gate["choices"]))

    def test_two_seat_room_persists_and_scores_only_closed_gates(self):
        clock = SimpleNamespace(now=100.0)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(store, SQLITE_PATH=Path(folder) / "race.sqlite", DATABASE_URL=""),
            patch.object(races, "time", SimpleNamespace(time=lambda: clock.now, monotonic=races.time.monotonic)),
            patch.object(circuit_coach, "time", SimpleNamespace(time=lambda: clock.now)),
            TestClient(app) as client,
        ):
            self.login_as(client, "candidate")
            created = client.post("/v1/races", json={"name": "Nightshift", "car": "formula", "difficulty": "hard"})
            self.assertEqual(created.status_code, 201)
            host = created.json()
            url = "/v1/races/" + host["room"]["code"]
            host_token = {"X-Race-Token": host["token"]}
            self.assertEqual(client.get(url).status_code, 401)
            self.assertEqual(client.post(url + "/start", headers=host_token).status_code, 409)

            guest = client.post(url + "/join", json={"name": "Overclock", "car": "wedge"}).json()
            self.assertEqual(guest["room"]["difficulty"], "hard")
            guest_token = {"X-Race-Token": guest["token"]}
            coaching_url = "/v1/circuit-coach"
            guest_seat = {"code": host["room"]["code"], "token": guest["token"]}
            self.assertEqual(client.post(url + "/join", json={"name": "Third", "car": "formula"}).status_code, 409)
            self.assertEqual(client.post(url + "/start", headers=guest_token).status_code, 403)
            updated = client.post(url + "/car", headers=guest_token, json={"car": "rally"}).json()
            self.assertEqual(updated["players"][1]["car"], "rally")

            # A fresh connection with the saved seat still has host privileges.
            restored = client.get(url, headers=host_token).json()
            self.assertEqual(restored["you"]["id"], restored["host"])
            self.assertEqual(restored["players"][1]["name"], "Overclock")
            self.assertEqual(restored["players"][1]["car"], "rally")
            started = client.post(url + "/start", headers=host_token).json()
            self.assertEqual(started["state"], "countdown")
            self.assertEqual(client.post(coaching_url, json=guest_seat).status_code, 409)
            self.assertEqual(client.post(coaching_url, json={**guest_seat, "token": "A" * 43}).status_code, 404)
            self.assertIsNone(started["gate"])
            self.assertEqual(client.post(url + "/car", headers=guest_token, json={"car": "wedge"}).status_code, 409)
            self.assertEqual(client.post(url + "/answer", headers=host_token, json={"gate": 0, "choice": 0}).status_code, 409)

            bank = questions_for("hard")
            skills = set()
            latest = started
            for index in range(races.GATES):
                opens, deadline = latest["schedule"][index]
                self.assertAlmostEqual(deadline - opens, races.WINDOWS["hard"])
                clock.now = started["starts"] + opens + .1
                host_view = client.get(url, headers=host_token).json()
                guest_view = client.get(url, headers=guest_token).json()
                self.assertEqual(host_view["gate"], guest_view["gate"])
                self.assertEqual(host_view["gate"]["index"], index)
                self.assertEqual(set(host_view["gate"]), {"index", "skill", "task", "brief", "opens", "closes", "choices"})
                self.assertTrue(host_view["gate"]["brief"])
                authored = bank[host_view["gate"]["task"]]
                skills.add(host_view["gate"]["skill"])
                best = host_view["gate"]["choices"].index(authored["choices"][0]["text"])
                middle = host_view["gate"]["choices"].index(authored["choices"][1]["text"])

                answer = {"gate": index, "choice": best}
                self.assertEqual(client.post(url + "/answer", headers=host_token, json=answer).status_code, 200)
                self.assertEqual(client.post(url + "/answer", headers=host_token, json=answer).status_code, 200)
                self.assertEqual(client.post(url + "/answer", headers=host_token, json={**answer, "choice": middle}).status_code, 409)
                view = client.get(url, headers=guest_token).json()
                self.assertTrue(view["players"][0]["answered"])
                self.assertEqual(view["players"][0]["score"], index * 20)
                self.assertIsNone(view["you"]["locked_choice"])
                self.assertEqual(view["schedule"][index][1], deadline)
                if index < 4:
                    response = client.post(url + "/answer", headers=guest_token,
                                           json={"gate": index, "choice": middle})
                    self.assertEqual(response.status_code, 200)
                    both_locked = response.json()
                    self.assertTrue(all(driver["answered"] for driver in both_locked["players"]))
                    self.assertEqual(both_locked["players"][0]["score"], index * 20)
                    self.assertAlmostEqual(both_locked["gate"]["closes"] - clock.now, .65)
                    deadline = both_locked["schedule"][index][1]
                    self.assertAlmostEqual(both_locked["schedule"][index + 1][0] - deadline, races.GATE_BREAK)

                clock.now = started["starts"] + deadline + .1
                if index == 4:
                    self.assertEqual(client.post(url + "/answer", headers=guest_token,
                                                 json={"gate": index, "choice": best}).status_code, 409)
                latest = client.get(url, headers=guest_token).json()
                self.assertEqual(latest["players"][0]["boosts"], [20] * (index + 1))
                self.assertIn("feedback", latest["you"]["receipts"][-1])
                self.assertNotIn("options", latest["you"]["receipts"][-1])
                self.assertNotIn("receipts", latest["players"][0])

            self.assertEqual(skills, set(races.SKILLS))
            clock.now = started["starts"] + latest["timing"]["duration"] + .1
            with client.stream("GET", url + "/events", headers=host_token) as stream:
                self.assertIn("text/event-stream", stream.headers["content-type"])
                scoreboard = json.loads(next(stream.iter_lines()).removeprefix("data: "))
            self.assertEqual(scoreboard["state"], "results")
            self.assertEqual(scoreboard["winners"], [started["host"]])
            self.assertEqual([driver["score"] for driver in scoreboard["players"]], [100, 40])
            guest_result = client.get(url, headers=guest_token).json()
            receipts = guest_result["you"]["receipts"]
            self.assertEqual(len(receipts), races.GATES)
            for row in receipts:
                self.assertEqual(sorted(option["points"] for option in row["options"]), [0, 10, 20])
                self.assertTrue(all(option["feedback"] for option in row["options"]))
                if row["selected_index"] is not None:
                    self.assertEqual(row["options"][row["selected_index"]]["text"], row["selected"])
            self.assertEqual(sum(row["selected_index"] is None for row in receipts), 1)
            history = client.post("/v1/races/history", json={"previous": [guest_seat]}).json()
            self.assertEqual(history[0]["receipts"], receipts)

            def pick_alternative(state, questions, **_):
                self.assertNotIn("Nightshift", state)
                choice = list(questions["focus"]["criteria"])[1]
                return {"focus": {"choice": choice, "probabilities": {choice: 0.9}}}

            with patch.object(intelligence, "laya_predict", side_effect=pick_alternative):
                tip = client.post(coaching_url, json=guest_seat).json()
            self.assertEqual(tip["source"], "laya")
            self.assertEqual(tip["tip"], receipts[tip["gate"]]["best_feedback"])
            with patch.object(intelligence, "laya_predict", side_effect=TimeoutError):
                fallback = client.post(coaching_url, json=guest_seat).json()
            self.assertEqual(fallback["source"], "guide")
            self.assertEqual(client.get(url, headers=guest_token).json()["winners"], scoreboard["winners"])

            clock.now += races.ROOM_SECONDS
            self.assertEqual(client.get(url, headers=host_token).status_code, 410)

    def test_rematch_rotates_against_both_players_and_keeps_private_history(self):
        clock = SimpleNamespace(now=100.0)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(store, SQLITE_PATH=Path(folder) / "race.sqlite", DATABASE_URL=""),
            patch.object(races, "time", SimpleNamespace(time=lambda: clock.now, monotonic=races.time.monotonic)),
            TestClient(app) as client,
        ):
            self.login_as(client, "candidate")
            def open_race(host_history, guest_history, difficulty="medium"):
                host = client.post("/v1/races", json={"name": "Nightshift", "car": "formula",
                                                    "difficulty": difficulty, "previous": host_history}).json()
                code = host["room"]["code"]
                guest = client.post(f"/v1/races/{code}/join", json={"name": "Overclock", "car": "wedge",
                                                                   "previous": guest_history}).json()
                seats = [{"code": code, "token": driver["token"]} for driver in (host, guest)]
                headers = {"X-Race-Token": host["token"]}
                self.assertEqual(guest["room"]["difficulty"], difficulty)
                started = client.post(f"/v1/races/{code}/start", headers=headers).json()
                self.assertEqual(started["state"], "countdown")
                return seats, started, headers

            first_seats, first, host_headers = open_race([], [])
            self.assertEqual(client.post("/v1/races/history", json={"previous": first_seats}).json(), [])
            clock.now = first["starts"] + first["schedule"][0][0] + .5
            sid = first_seats[0]["code"]
            first_view = client.get(f"/v1/races/{sid}", headers=host_headers).json()
            first_gate = first_view["gate"]
            best = questions_for("medium")[first_gate["task"]]["choices"][0]["text"]
            chosen = first_gate["choices"].index(best)
            self.assertEqual(client.post(f"/v1/races/{sid}/answer", headers=host_headers,
                                         json={"gate": 0, "choice": chosen}).status_code, 200)
            clock.now = first["starts"] + first["timing"]["duration"] + 1

            # Only the guest supplies an older seat. The host's new questions still avoid it.
            second_seats, _, _ = open_race([], [first_seats[1]])
            with store.db() as conn:
                first_room, second_room = (
                    json.loads(conn.execute(store.sql("SELECT data FROM race_rooms WHERE code = ?"),
                                            (seat["code"],)).fetchone()[0])
                    for seat in (first_seats[0], second_seats[0])
                )
            self.assertTrue({q["id"] for q in first_room["questions"]}.isdisjoint(
                            q["id"] for q in second_room["questions"]))

            clock.now += races.ROOM_SECONDS
            history = client.post("/v1/races/history", json={"previous": [first_seats[0]]}).json()
            self.assertEqual(len(history), 1)
            self.assertEqual((history[0]["difficulty"], history[0]["score"], history[0]["opponent_score"]), ("medium", 20, 0))
            self.assertEqual(history[0]["receipts"][0]["task"], first_gate["task"])
            self.assertEqual(history[0]["receipts"][0]["selected"], best)
            # The answer keys returned are only those of the questions raced in that room.
            self.assertEqual([row["task"] for row in history[0]["receipts"]],
                             [question["task"] for question in first_room["questions"]])
            self.assertEqual(client.post("/v1/races/history", json={
                "previous": [{"code": sid, "token": "x" * 43}]
            }).json(), [])

    def test_lobby_seats_can_be_left_removed_and_reclaimed(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(store, SQLITE_PATH=Path(folder) / "race.sqlite", DATABASE_URL=""),
            TestClient(app) as host_client,
        ):
            self.login_as(host_client, "candidate")
            def candidate(email):
                client = TestClient(app)
                response = client.post("/v1/account/signup", json={"name": "Driver", "email": email,
                                       "password": "race-test-password", "invitation": ""})
                self.assertEqual(response.status_code, 201, response.text)
                return client
            stranger, friend = candidate("stranger@example.test"), candidate("friend@example.test")
            published = []
            updates = host_client.app.state.race_updates
            original_publish = updates.publish
            def record(code, revision, room=None):
                published.append(revision)
                original_publish(code, revision, room)

            with patch.object(updates, "publish", side_effect=record):
                host = host_client.post("/v1/races", json={"name": "Nightshift", "car": "formula"}).json()
                url = "/v1/races/" + host["room"]["code"]
                host_seat = {"X-Race-Token": host["token"]}
                intruder = stranger.post(url + "/join", json={"name": "Intruder", "car": "wedge"}).json()
                self.assertEqual(friend.post(url + "/join", json={"name": "Friend", "car": "rally"}).status_code, 409)

                # The host frees the seat held by someone who joined with the shared code.
                removal = {"player": intruder["room"]["you"]["id"]}
                self.assertEqual(stranger.post(url + "/kick", json={"player": host["room"]["host"]},
                                               headers={"X-Race-Token": intruder["token"]}).status_code, 403)
                kicked = host_client.post(url + "/kick", json=removal, headers=host_seat)
                self.assertEqual(kicked.status_code, 200, kicked.text)
                self.assertEqual([driver["name"] for driver in kicked.json()["players"]], ["Nightshift"])
                self.assertEqual(published[-1], kicked.json()["sequence"])
                self.assertEqual(stranger.get(url, headers={"X-Race-Token": intruder["token"]}).status_code, 403)
                self.assertEqual(stranger.post(url + "/join", json={"name": "Intruder", "car": "wedge"}).status_code, 403)
                self.assertEqual(host_client.post(url + "/kick", json=removal, headers=host_seat).status_code, 200)

                # A new tab of the same account reclaims its seat instead of hitting a full room.
                first_tab = friend.post(url + "/join", json={"name": "Friend", "car": "rally"}).json()
                second_tab = friend.post(url + "/join", json={"name": "Other tab", "car": "wedge"})
                self.assertEqual(second_tab.status_code, 200, second_tab.text)
                reclaimed = second_tab.json()
                self.assertEqual(reclaimed["room"]["you"]["id"], first_tab["room"]["you"]["id"])
                self.assertEqual([driver["car"] for driver in reclaimed["room"]["players"]], ["formula", "wedge"])
                self.assertEqual(friend.get(url, headers={"X-Race-Token": first_tab["token"]}).status_code, 403)
                friend_seat = {"X-Race-Token": reclaimed["token"]}
                self.assertEqual(friend.post(url + "/kick", json=removal, headers=friend_seat).status_code, 403)
                restored_host = host_client.post(url + "/join", json={"name": "nightshift", "car": "formula"}).json()
                self.assertEqual(restored_host["room"]["you"]["id"], host["room"]["host"])
                self.assertEqual(host_client.get(url, headers=host_seat).status_code, 403)
                host_seat = {"X-Race-Token": restored_host["token"]}

                # A guest can give up the seat and come back while the room is in the lobby.
                self.assertEqual(friend.post(url + "/leave", headers=friend_seat).status_code, 204)
                self.assertEqual(len(host_client.get(url, headers=host_seat).json()["players"]), 1)
                self.assertEqual(friend.get(url, headers=friend_seat).status_code, 403)
                self.assertEqual(friend.post(url + "/join", json={"name": "Friend", "car": "rally"}).status_code, 200)

                # The host leaving closes the room for everyone.
                before = len(published)
                self.assertEqual(host_client.post(url + "/leave", headers=host_seat).status_code, 204)
                self.assertEqual(len(published), before + 1)
                closed = friend.get(url, headers=friend_seat)
                self.assertEqual(closed.status_code, 410)
                self.assertEqual(closed.json()["detail"], "The host closed this room.")
                self.assertEqual(stranger.post(url + "/join", json={"name": "Late", "car": "wedge"}).status_code, 410)

            started = host_client.post("/v1/races", json={"name": "Nightshift", "car": "formula"}).json()
            url = "/v1/races/" + started["room"]["code"]
            host_seat = {"X-Race-Token": started["token"]}
            guest = friend.post(url + "/join", json={"name": "Friend", "car": "rally"}).json()
            self.assertEqual(host_client.post(url + "/start", headers=host_seat).status_code, 200)
            for client, path, seat_token, body in ((friend, "/leave", guest["token"], None),
                                                   (host_client, "/leave", started["token"], None),
                                                   (host_client, "/kick", started["token"], {"player": guest["room"]["you"]["id"]})):
                self.assertEqual(client.post(url + path, json=body, headers={"X-Race-Token": seat_token}).status_code, 409)
            self.assertEqual(friend.post(url + "/join", json={"name": "Friend", "car": "rally"}).status_code, 409)

    def test_option_length_does_not_reveal_the_best_prompt(self):
        questions = [question for groups in BANK.values() for group in groups for question in group]
        longest = 0
        for question in questions:
            best, *others = (len(choice["text"]) for choice in question["choices"])
            longest += best > max(others)
            self.assertLessEqual(best, circuit_management.LENGTH_TELL * max(others), question["id"])
        share = longest / len(questions)
        print(f"Best option is the longest in {longest}/{len(questions)} questions ({share:.0%}).")
        self.assertLessEqual(share, .4)

        authored = {"difficulty": "easy", "skill": races.SKILLS[0], "task": "Total a basket.", "choices": [
            {"text": "Write total(prices) returning their sum, or 0 for an empty list.", "feedback": "Complete."},
            {"text": "Sum the prices.", "feedback": "Close."},
            {"text": "Make it good.", "feedback": "Vague."},
        ]}
        with self.assertRaisesRegex(ValidationError, "more than 30% longer"):
            circuit_management.CircuitQuestion(**authored)
        authored["choices"][1]["text"] = "Write a function that adds up every price in the basket list."
        circuit_management.CircuitQuestion(**authored)
