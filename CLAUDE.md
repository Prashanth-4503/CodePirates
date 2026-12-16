# CLAUDE.md

Context for Claude Code sessions (local or cloud) working on this fork. The product is ProofLoop: timed, AI-assisted coding assessments with on-device proctoring. Read README.md for full behaviour; this file holds what a new session needs to continue the current work.

## Repositories and branches

- Upstream: `WLiam18/CodePirates` (owner William). Collaborator access granted; `main` there is the deployed branch.
- This fork: `Prashanth-4503/CodePirates`. Work happens on `feature/proctoring-security`, then is pushed to upstream `main` when asked.
- Vercel Hobby only auto-deploys commits authored by the project owner. Commits from this account are built but not deployed until William clicks Redeploy, or merges a pull request himself. Prefer opening a PR to upstream for anything that must go live.
- Never force-push `main`, never rewrite authorship.

## Layout

- `app/`, `components/`, `lib/`: Next.js 15 / React 19 frontend. Proctoring UI: `components/assessment-proctor.tsx` (candidate), `components/assessment-proctor-vision.ts` (MediaPipe + Tesseract loop), `components/proctoring-review.tsx` (security report, live dashboard, appeals), `lib/proctor-signals.ts` (Episode confirmation), `lib/proctor-devices.ts` (screen share, mic), `lib/face-identity.ts` (face-api embeddings, liveness, ID match).
- `api/`: FastAPI. `api/main.py` endpoints, `api/proctoring.py` warning policy (5 warnings, 6th counted violation terminates; COUNTED vs review-only), `api/store.py` persistence (PostgreSQL or SQLite, optimistic revisions, `proctor_presence` session lock), `api/live_frames.py` (in-memory live screen frames), `api/runner.py` + `api/wasi_*` (sandboxed execution), `api/accounts.py` (sign-up with email verification, rate limits).
- `tests/`: Python tests and Node tests (`*.test.mts`, `*.test.mjs`).
- `scripts/load_proctoring.py`: multi-process load test (1,000 candidates measured: 0 failures, heartbeat p95 75 ms).

## Verify before pushing

```sh
python -m venv .venv && . .venv/bin/activate   # Windows: .venv/Scripts/python
pip install -r requirements.txt pytest
PYTHONPATH=tests python -m pytest -q -p no:cacheprovider tests   # expect 117 passed, 7 skipped (Docker/WASI/Redis tests skip)
npm ci
npx tsc --noEmit
node --test tests/*.test.mts tests/*.test.mjs                    # Node 24 strips TS types
npm run build
```

CI (`.github/workflows/ci.yml`) also runs the Docker-backed tests; check it after every push to upstream.

## Agreed decisions

- Detection uses MediaPipe (Apache-2.0), not Ultralytics YOLO (AGPL). The int8 EfficientDet model must run on the CPU delegate: the GPU delegate silently returns no detections.
- Serious violations count as warnings (tab/window exit, phone, extra person, face missing 5 s, camera/mic/screen-share loss, paste, second session, identity mismatch). Head turns, noise, lighting, typing bursts are review-only.
- An uncertain ID blocks the start until a reviewer approves it; only identities in `review` can be decided.
- Live screen frames are memory-only and never stored; interval `PROOFLOOP_LIVE_FRAME_SECONDS` (0 = off).
- Pushes go to upstream `main` only when the user asks.

## Open work (priority order, from the 20-question technical evaluation)

1. Evidence images are base64 rows in PostgreSQL (`assessment_incident_images`): move to Cloudflare R2 with pre-signed URLs, metadata only in the DB.
2. Head pose is a 2D nose/eye ratio, left/right only: add MediaPipe Face Landmarker facial transformation matrix (yaw/pitch/roll) with neutral calibration and up/down.
3. No High/Medium/Low severity: add a normalised `incidents` table with severity, compound indexes, per-attempt counters, paginated reports.
4. No measured accuracy: validation study (precision/recall/F1, confusion matrix) for the demo scenarios.
5. Dashboard polls every 6 s: Server-Sent Events via PostgreSQL LISTEN/NOTIFY or Redis, risk score, alerts.
6. Load test covers proctoring only: add k6 for 600 users with prompts, runs and submissions, recording CPU/RAM.
7. Hosting: Hetzner (2 API + runner nodes, load balancer) + R2; live frames to Redis before running several API replicas. Vercel Hobby sandboxes stop at ~45 min, too short for a 1-hour exam.
8. DPDP: grievance contact, erasure requests, app-level encryption of ID photos, evidence-view audit log.
9. Low-end devices: MediaPipe in a Web Worker, adaptive cadence.

The evaluation deck lives in the user's Claude artifacts ("Vibe coding assessment platform: technical evaluation"); `docs/presentation/` holds the exported .pptx.
