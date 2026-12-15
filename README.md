# CodePirates

## ProofLoop Assessment Studio

ProofLoop runs timed AI-assisted coding assessments. Candidates inspect live Groq proposals, exercise them against public tests, submit for hidden evaluation, and use AI to diagnose and repair a deterministic regression. Evaluators can inspect how each prompt, code revision, and test contributed to the score and export the results as an Excel workbook.

### Run locally

Requires Node.js 22 or later, Python 3.12, and a running Docker daemon.

```sh
cp .env.example .env
python -m venv .venv
. .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.8.0+cpu'
python -m pip install -r requirements.txt -r requirements-laya.txt
python -m api.preload
docker pull python:3.12-alpine
docker pull node:22-alpine
npm ci
python -m api.seed
npm run dev
```

Set different random values for `ADMIN_ACCESS_KEY` and `EVALUATOR_ACCESS_KEY` in `.env`. Set `GROQ_API_KEY` there for a host-managed key, or enter a candidate key in **Provider settings**. Candidate keys stay in browser session storage and go to Groq via the assessment server. They are never written to assessment records. The Groq default is `openai/gpt-oss-120b`. Groq applies account-wide quotas and may return rate-limit errors during bursts.

Open http://localhost:3000 to create a candidate account or try a timed practice assessment. The seed command adds five labeled synthetic scorecards using actual sandbox results and illustrative prompt and usage receipts. Open `/practice?mode=legacy` with the configured access keys to review them.

### Provision hiring staff

Public password and Google registration creates candidate accounts for personal practice. Staff access requires a one-time invitation for the recipient's email address. A password account must confirm its email before the invitation is accepted. The confirmation link accepts it automatically.

From a trusted deployment shell with `DATABASE_URL` and `PROOFLOOP_APP_ORIGIN` set, issue an administrator invitation for a verified recipient.

```sh
python -m api.provision_admin administrator@example.com --workspace "Engineering Hiring"
```

Share the generated link privately with that recipient. It expires after 24 hours. Use `--workspace-id <id>` to provision an administrator for an existing workspace and retain its assessments and drives. Legacy self-assigned staff roles are treated as candidate access until a staff invitation is accepted.

For an existing Google-linked account, the deployment operator can also configure one initial invitation through the hosting dashboard. Generate a random URL-safe token of 32 bytes and set the server-side `PROOFLOOP_INITIAL_ADMIN_INVITATION` value to `<SHA-256 hex of token>:<account ID>:<workspace ID>:<Unix expiry>`. The expiry must be within 24 hours. Deploy and share `/sign-in#invite=<token>` privately. Only the specified account can accept the link using its linked Google identity while it belongs to that workspace. Remove the setting after acceptance or expiry.

Approved administrators use **Team access** to invite evaluators, renew or cancel pending invitations, and remove evaluator access. An existing candidate signs in from the invitation to add evaluator access to the same account. Original candidate attempts remain associated with their owner. Removing an evaluator invalidates their account sessions and returns them to personal practice.

### Client operations

Open `/operations` and choose **Continue with Google** using the approved, existing Google-linked ProofLoop operator account. Approved accounts also see **Operations** in the workspace sidebar. The operator’s internal account ID is configured as `PROOFLOOP_OPERATOR_ACCOUNT_ID` on the server. Operator sessions have their own cookie and expire after one hour.

In **Global assessments**, operators save drafts and validate challenges before publishing them to the independent practice library. Client workspaces use their private challenge libraries and bundled starters for their own assignments. In **Prompt Circuit**, operators edit and publish duel questions by difficulty and skill, review the option feedback, and pause or resume new room creation. Active races retain the questions selected when they started.

Use **Create client workspace** for a new organization. Enter its name and the email of its first administrator. ProofLoop creates an isolated workspace and queues a one-time invitation when external mail is enabled. Share the link privately if mail is unavailable. Use **Renew** to replace an unaccepted invitation. Client administrators can personalize the display name under **Team access → Workspace settings**. Operations retains the original organization name and stable workspace ID, and shows first-admin setup status, provisioning events, database status, and global counts of queued and accepted mail. Client assessments, learner rosters, prompt histories, and scorecards are available to authorized staff within each workspace.

### Training cohorts

Workspace administrators open **Training cohorts**, then import an Excel roster containing `Name`, `Email`, and optional `Department` and `Employee ID` columns. Schedule a baseline round and subsequent rounds against the same roster. Each round uses one published challenge for the whole cohort, a check-in window, and a private link per learner. The link requires sign-in with the invited email. After first check-in, the learner sees the cohort's assignments in **My assessments**.

Each cohort belongs to one organization. A learner’s first check-in links their candidate account to the invited cohort. Their assignments then show the organization and cohort in **My training rounds**. Staff can review attempts from their assigned rounds. The organization’s private challenges are available through its cohort rounds, placement drives, and individual invitations. In **Scorecards**, choose an assessment type and select a specific cohort or placement drive. Individual invitations have their own scorecards under **Assessments**. The displayed metrics and Excel export follow the selected assessment type and group.

Administrators and evaluators can see submission status, completed scores, token use, and score changes across rounds. Use **Scorecards** for the full evidence and **Export progress** for an Excel report. Use similarly difficult challenges to interpret score changes. Placement drives continue to support separate recruiting batches.

### Individual assessments and placement drives

Open **Workspace challenges** and select **New challenge**. Enter a title and brief, then choose **Generate draft**. ProofLoop uses the configured Groq provider to draft the candidate brief, starter, reference solution, injected bug, and a mix of public and hidden test cases. The expected results and visibility can be edited in the test case table. **Duplicate** starts from an existing challenge. **Validate and publish** runs the reference against every test and verifies a public case reproduces the injected bug. The global assessment library uses the same authoring flow.

Open **Assessments** to choose a published challenge and invite one candidate. Links and QR codes are valid immediately for seven days. The timer starts on check-in and the same link resumes the existing attempt. Results stay with the inviting workspace.

Use **Placement drives** when hiring teams want to run a scheduled batch:

1. Sign in to a provisioned administrator account. Use **Team access** to generate one-time evaluator invitations. Evaluators can review and export scorecards for their workspace.
2. Open **Placement drives** and create a drive. Upload an Excel workbook with `Name` and `Email` headers in its first row. `Department` and `Candidate ID` are optional. The workspace provides a downloadable template.
3. Select a published challenge pool and schedule the check-in window. The server freezes the challenge versions and assigns one randomly shuffled challenge to each candidate, balanced across the pool.
4. Export the invitation spreadsheet or open an individual invite to download its QR code. Share each candidate's code or link privately. New placement drives allow a private system check 15 minutes early. The opening time controls access to the challenge. Closing is the exclusive cutoff for starting. Every candidate who starts receives the full duration and can resume on their original device until their personal deadline. Existing invitations, direct assessments and training rounds retain their scheduled end limits.

### Assessment sequence

1. Validate and publish a challenge containing at least one public case, one hidden case, and one public debug case. Publishing checks the reference and requires a reproducible regression on a public case. Existing candidate sessions keep their published challenge snapshot.
2. Prompt the assistant, review the code diff, and apply the proposal. Run public cases and attach a specific failure to any refinement prompt. Applying a proposal saves the revision to the server. The same browser tab can resume after refresh.
3. Check submission against all tests. A full pass freezes the build revision and injects the configured regression into the postprocessor. The debug suite includes regression and ordinary behavior checks.
4. Attach the reproduced public failure to a debug prompt, describe the mismatch, inspect the proposed adapter repair, and resubmit. The passing solution is frozen during debugging. The evaluator can inspect both checkpoints, prompt evidence, adjustment history, test results, and token receipts.

The assessment code pane is read-only. Candidates change the code by applying AI proposals. The code pane and prompt composer block pasted text and log the attempt without collecting clipboard contents. Submission evaluates the applied revision saved on the server. Reloading the attempt resumes progress, and retrying the same request ID reuses its saved result. If the isolated test runner is temporarily unavailable, ProofLoop retries and keeps the submitted revision available.

### Prompt Circuit

Sign in as a candidate and open **Prompt Circuit** from **My assessments**. Pick one of three cars and take an untimed solo practice lap or host a two-player duel. Share the six-character code or invite link with another candidate to fill the second seat. The **Garage** link saves your seat in the current tab, so **Resume room** restores the same driver and host role. **PromptProof Labs** is also available from **My assessments**.

The 3D cars drive two laps around Solstice Circuit. At each of five gates, choose the best of three prompts alongside the moving track. Each gate awards 0, 10, or 20 points and converts those points into an on-track boost. The server synchronizes the gate clock, car selections, locked-in status, and scores. The highest total wins, with equal scores sharing the win. The curated prompt bank and debrief make the game playable without a model call. The full assessments still use the configured AI provider.

The host picks Easy, Medium, or Hard. Each race draws one question per skill from that level's 15-question bank and prioritizes questions neither driver has seen recently. Once a skill's bank has been seen, its oldest question returns. **Recent races** in the garage opens scores and feedback from this browser, including finished races whose room links have expired.

Each gate has a scenario and a short decision criterion. Easy, Medium, and Hard allow up to 25, 35, and 50 seconds per gate respectively. When both drivers lock a choice, the server reveals the feedback and advances the race early. Answer speed does not affect points.

After a duel or solo practice lap, the debrief shows the player's choice, points, the strongest prompt, and the authored feedback for all three options. Duel players can request a practice tip after the finish. Laya can choose one of the two weakest attempted gates as a practice focus using that driver's answers. If the grader is busy or uncertain, the game uses the authored guide. Points and the finish order come from the answer key.

The race feed pushes committed room changes over server-sent events. For a deployment with multiple API processes, use a session-mode or direct PostgreSQL connection so the LISTEN relay can fan out changes across processes. Clients that reconnect with their saved seat receive the latest room snapshot and recalibrate their clocks.

The original glTF assets and garage renders can be regenerated with `blender -b -t 4 -P scripts/circuit_assets.py`.

### Scoring and token accounting

Laya runs the `convaiinnovations/laya` decision checkpoint in a local worker process, with a single inference slot and a 55-second deadline. It keeps the checkpoint weights in their saved precision and converts them on access for faster CPU inference within the assessment sandbox memory limit. A final evaluation submits the initial build prompt and a distinct follow-up selected from build or debug. Evidence records cite the evaluated prompt and its attached public run and revision. Only partial-credit criteria are sent for local corroboration. The automatic rubric determines points, even when Laya abstains or disagrees. Model confidence is advisory, not a probability of misconduct. Evaluator adjustments retain the original points. Prompt Quality is worth 40, Prompt Improvement 10, Build Tests 30, and Debug Tests 20. Test components use weighted pass fractions.

The original prompt transcript and code revisions remain in storage. The compact context includes canonical instructions, the current source file, selected public evidence, recent diffs, and a rolling checkpoint of prior requirements and failures. A local GPT-OSS Harmony tokenizer estimates context before each call. The server reserves input headroom, taking observed provider overhead into account, and caps completion tokens against the remaining budget. The settled budget always uses actual Groq input and completion counts. Cached input and reasoning tokens are subsets of their respective counts. Groq’s prompt framing can differ from local estimates, so any overage stays visible and further requests are blocked. The estimated full-history comparison adds the locally measured context difference to actual usage, assuming the same output length, without sending a second request. Savings, caching, and the full-history comparison are available in evaluator analytics and Excel. Candidates see actual tokens used, remaining budget, and prompt guidance. Laya grading consumes zero Groq tokens. Candidates can continue reviewing proposals, testing, and submitting after the AI budget is exhausted.

### Assessment proctoring

Proctored attempts start with a consent screen. Use a desktop browser with WebGL, camera, microphone, screen sharing and full-screen support. The candidate shares their entire screen; a window or tab share is refused where the browser reports the surface. The microphone stays on for the whole attempt and is analysed locally for mute, digital silence and sustained noise. Audio is never recorded or uploaded. The camera checks light, framing and stability. Extra displays block entry where the browser reports them. Candidates confirm one display and disabled extensions themselves. Offer an alternative assessment if a candidate cannot meet the device or room requirements.

The candidate captures or uploads two views, one of their room and one of the desk. Local object detection and English OCR look for people, phones, books, legible text, calendar-like date clusters and multiple loose objects. Only accepted views are uploaded when starting. The server verifies image format, dimensions, contrast and distinct views and re-encodes them without metadata. Neither a photo nor a client report proves the room is clear. Photos can be staged. The timer starts only after acceptance. New placement invitations show a start cutoff and a separate finish limit.

The API issues a short-lived pass for assessment actions. A candidate can receive five warnings; the sixth confirmed violation ends the attempt. Each of these adds a warning: switching tabs, leaving full screen, a phone or another person in view, the face out of frame for five seconds, turning off the camera or microphone, stopping screen sharing, a blocked paste or bulk insertion, opening the attempt in a second session, and a face that does not match the registration. Detectors report once per continuous episode, so a phone held up for a minute is one warning and showing it again later is another. The server also ignores a second report of the same kind within eight seconds. Camera, microphone, screen-share and window losses pause actions while the server timer continues. Lighting, background movement, noise, typing bursts, head turns, reading material, connection loss and Developer Tools shortcuts are review-only. The candidate sees each warning and a final-warning notice. Browser telemetry is client-reported. Source revisions, attempt limits, deadlines, and scores are enforced by the server.

The camera preview checks for a face out of frame, multiple faces or bodies, sustained head turns, visible phones and books, and readable print in sampled frames. MediaPipe and Tesseract run in the browser using same-origin model files, on the GPU where available. The object pass runs every 200 ms and confirms a phone on two of three frames, about 0.4 s after it appears. Extracted text stays on the device. A browser can handle Developer Tools commands itself before the page receives them. Browser-managed lockdown requires a separate managed exam environment.

A recorded phone incident adds a **Phone review** badge to the scorecard. With email delivery enabled, workspace assignments send one review alert per drive per five-minute interval to each workspace evaluator. Workspace admins receive the alert when the workspace has no evaluator. The email links to sign-in protected scorecards and camera evidence stays in ProofLoop.

The browser keeps up to 12 silent frames in memory at about four samples per second. A signal can attach a still and a short pre-incident recording. The API encodes frames as animated WebP in a worker process, with a maximum of 30 clips per attempt. Tab-close delivery has a smaller upload limit and may include only a still. Unsent signals are retried until they reach the server, including after a disconnect. No continuous video, screen recording or microphone audio is stored. Workspace reviewers can open media in the scorecard for `PROOFLOOP_EVIDENCE_RETENTION_DAYS` (default 30) days. Expiry is enforced at read time and the evidence worker purges expired rows. Administrators can delete an ended attempt's media early from its security report. Monitor storage and purge jobs before large drives.

Named reviewers can clear or escalate an incident with a reason. Clearing a counted incident removes its warning as a false positive. The history stays private to reviewers. Each scorecard has a security report with the violation history, warning numbers, detector confidence, observation and receipt times, termination details and identity check. Staff see attempts in progress under **Live proctoring**. A candidate can appeal a terminated or rejected attempt once within 14 days; an administrator who overturns the appeal issues a retest. New guest invitations bind to the first browser that redeems them via an HttpOnly cookie. If the cookie is lost the organizer must verify identity before issuing a replacement assessment. Keep codes private before redemption.

#### Identity verification and single session

Setup registers the candidate's face with a randomized head-turn liveness check, then the candidate holds a government photo ID to the camera or uploads it. In the browser, face embeddings from the MIT-licensed `@vladmandic/face-api` compare the registered face with the ID portrait, and OCR checks the printed name against the candidate name. Embeddings never leave the device; the server receives the face and ID photos, the match distance and the liveness and name results. ID capture counts down three seconds so the candidate can raise the card, and requires printed ID text; when the candidate is also in view, the ID portrait must be clearly the smaller face, so a selfie cannot stand in for the ID. A clear match is verified automatically and the test can start. Anything uncertain shows as **needs check-in review** in the scorecard's security report and on **Live proctoring**: the photos are uploaded, the candidate waits with the timer stopped, and the test starts only after a reviewer approves. A rejection ends the attempt. The live face is compared with the registration every six seconds. Set `PROOFLOOP_IDENTITY_CHECK=0` to turn identity verification off.

**Live proctoring** shows a grid of each running candidate's shared screen and camera, refreshed every `PROOFLOOP_LIVE_FRAME_SECONDS` seconds (default 10; `0` turns live viewing off). Only the latest image per candidate is held in the API's memory for 90 seconds; live images are never written to the database or kept as evidence. Each image passes through the Next.js proxy, so on metered hosting budget roughly one request and 30 KB per candidate per interval. With several API replicas, route one event to one replica. Add `?proctordebug=1` to an assessment URL to show the live phone score and detector latency while testing.

An attempt runs in one browser session. A duplicated tab is blocked at once. Another browser or device is refused while the original keeps sending heartbeats, including while paused, and the attempt records the refused session. A new session can take over only after the original has been silent for 45 seconds, for example after a crash, and the takeover is recorded.

Design references include [Pearson OnVUE requirements](https://www.pearsonvue.com/us/en/onvue/requirements.html) for cleared desks, devices and room checks and [Chrome management permissions](https://developer.chrome.com/docs/extensions/reference/api/management) for why ordinary web pages cannot audit all extensions. ProofLoop does not provide a native exam lockdown client or a 360-degree scan.

### Hosting

ProofLoop ships separate Next.js and FastAPI images. The [portable deployment guide](docs/portable-deployment.md) covers Docker Compose, managed PostgreSQL, isolated Judge0, and an AWS or Azure cutover.

Deploy the Next.js app from the repository root and set `ASSESSMENT_API_URL` to the HTTPS URL of the FastAPI service. Build the API with `Dockerfile.api` on a host with enough memory for the local Laya model. The image preloads Laya and the default Groq model tokenizer. Use managed PostgreSQL via `DATABASE_URL` and inject access keys and the optional shared Groq key through the hosting provider's secret settings.

For a shared deployment, configure a separately isolated Judge0 service using `JUDGE0_URL` and `JUDGE0_TOKEN`. Configure Judge0 to allow synchronous result reads, disable execution networking, and restrict inbound access to the assessment backend. The API sets per-execution resource limits. The Docker CLI fallback is for local development. Hosted deployments should never mount a Docker socket into the assessment API. Use new privately authored hidden cases for real hiring assessments, since the starter catalog is public source code.

For CI-style verification using real Docker test execution, run `TEST_DOCKER=1 python -m unittest discover -s tests -v`. Run `npm run build` to validate the production frontend.

### Vercel Hobby demo

The hosted demo deploys Next.js to Vercel and runs the Python API in a named Vercel Sandbox. Each code test runs in a
fresh Vercel Sandbox with networking disabled. The frontend authenticates its requests
to the API with a server-only proxy credential. The Sandbox stores demo data
and model assets on its snapshotted filesystem. Sandbox time, storage, and
traffic are subject to the team's free-tier limits and users may see a startup
delay when the Sandbox wakes. Use the external API, database, and runner
configuration above for production data.

The hosted race service runs in its own small Mumbai Sandbox near the shared Supabase database. It can start from a fresh Sandbox because room data and history live in PostgreSQL. The assessment API handles races while the regional service warms up.

Set `PROOFLOOP_VERCEL_SANDBOX=1`, `PROOFLOOP_PROXY_TOKEN`,
`ADMIN_ACCESS_KEY`, and `EVALUATOR_ACCESS_KEY` as server environment variables.
If deploying via uploaded files, set `PROOFLOOP_SOURCE_SHA` to the commit
published on GitHub for the backend to fetch. Git-connected builds use
`VERCEL_GIT_COMMIT_SHA`. The deployment uses its Vercel OIDC identity for Sandbox
access. For a shared demo, leave `GROQ_API_KEY` empty so each candidate uses
their own Groq credential in Provider settings.

## Google sign-in and email

- Configure a Google **Web application** OAuth client. Its redirect URI is the canonical ProofLoop origin followed by `/api/auth/callback/google`. For local development, register `http://localhost:3000/api/auth/callback/google` separately and set `PROOFLOOP_APP_ORIGIN=http://localhost:3000`. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `PROOFLOOP_APP_ORIGIN` as server environment variables.
- Google sign-up creates a candidate account or accepts a staff invitation for the Google account's verified email. Existing password users sign in first and use **Profile → Connect Google**. Both methods then use the same ProofLoop account and workspace role.
- Set `RESEND_API_KEY` and `RESEND_FROM`. For testing, use `ProofLoop <onboarding@resend.dev>` and set `RESEND_TEST_RECIPIENT` to the Resend account email. ProofLoop only queues messages addressed to that inbox in test mode. To deliver to candidates and evaluators, verify a domain with Resend and set `RESEND_FROM` to an address on it. The Free plan has a shared daily sending cap of 100 emails.
- Without a custom domain, verify a sender in Brevo, activate transactional sending, and set `BREVO_API_KEY` and `BREVO_FROM` in the hosting provider. ProofLoop uses Brevo when both are configured. Brevo's free plan includes 300 sends per day, and Brevo can substitute a compliant transactional sender address. QR codes are attached as PNG files with a clickable check-in link in the body. Check the provider dashboard for inbox delivery or bounces. [Sender requirements](https://help.brevo.com/hc/en-us/articles/14925263522578-Comply-with-Gmail-Yahoo-and-Microsoft-s-requirements-for-email-senders)
- Password sign-ups start unverified and receive a 24-hour, single-use confirmation link (`/verify-email`) instead of a welcome email. Until it is opened, the account can sign in and practice but cannot join a training cohort, accept a staff invitation, or connect Google. Signed-in users can resend the link from **Profile**. A password reset also confirms the address. Google sign-ups are confirmed by Google. Accounts created before this check are treated as confirmed. When email is disabled (no Brevo or Resend settings, as in local development), new accounts are confirmed immediately. In Resend test mode, only `RESEND_TEST_RECIPIENT` receives the link.
- Account emails never include the name typed at sign-up.
- Demo requests from the Teams page email `PROOFLOOP_DEMO_INBOX`, or the `PROOFLOOP_OPERATOR_ACCOUNT_ID` account when it is unset. At most 30 alerts are sent per hour; every request stays in the operations queue.
- Welcome, password reset, evaluator invitation, and individual assessment invitation emails are queued immediately. Placement drive QR emails become due 15 minutes before check-in opens, or immediately for short-notice drives. Candidates receive a receipt on submission. Evaluators and administrators receive a summary after a placement drive closes or an individual assessment finishes. Demo workspaces use manual share links. Email times default to India Standard Time and can be set through `PROOFLOOP_EMAIL_TIMEZONE`.
- Initial administrator invitations are also queued immediately. Training round invitations are due 15 minutes before opening, and training windows of at least two hours include one closing reminder for learners without a completed or timed-out attempt. Learners receive receipts and staff receive a round summary. In testing mode, use the Excel invitation export to distribute private check-in links.
- Email illustrations are served from `public/mail` at the canonical ProofLoop origin. The action links, time windows, and access codes are included as text so recipients can use the email when their inbox blocks images.
- The API workers grade queued submissions and submit the latest applied revision when a session reaches its server deadline. They keep deadlines and retry leases in the database. For the optional Supabase wake-up scheduler, set `PROOFLOOP_SUPABASE_SCHEDULER=1` in the API or Vercel host, and put the matching `PROOFLOOP_CRON_SECRET` and canonical origin in Vault. After the API initializes its tables, run [the scheduler SQL](scripts/supabase-notifications.sql) to wake a sleeping host when an assessment or email job is due. Keep the job and outbox tables in the private `proofloop` schema.
- Applied code, test results, and AI responses are saved server-side. The browser keeps unsent prompt drafts for the current attempt. A disconnect leaves the deadline running and evaluation uses the last applied revision. Evaluators can inspect and retry failed deadline evaluations. Browser-reported paste, tab, and connection events are review signals.
- For the hosted Sandbox cutover, set `DATABASE_URL` to the private DB role's pooler connection string and `PROOFLOOP_IMPORT_SQLITE=1`. Startup copies the persisted SQLite rows and writes the import marker in one PostgreSQL transaction. Preserve `DATABASE_URL` across releases after cutover. For a new install, leave `PROOFLOOP_IMPORT_SQLITE` unset.

### Running larger assessment events

The default API uses a bounded grading pool. PostgreSQL stores the pending revision, retry lease and deadline. A worker can reclaim a submission after an interrupted lease. To isolate grading on the portable deployment, start the API with the grading profile together:

```sh
PROOFLOOP_ASSESSMENT_WORKER=external docker compose --profile grading up -d --build --scale grader=2
```

Keep at least one grader running in external mode. Monitor the age and count of due rows in `assessment_jobs` and alert on worker exits. Keep the same environment and profile on subsequent deployments. The default embedded mode can also run alongside extra graders. Each replica needs separate memory for Laya and a PostgreSQL connection pool. Each defaults to four concurrent grades and three simultaneous case executions. Set `PROOFLOOP_GRADERS` and `PROOFLOOP_CASE_SLOTS` only after confirming runner and database capacity. Public test runs also use the API's case slots. Requests for the local model that cannot obtain a slot use the rubric fallback and require review.

Proctoring traffic is light per candidate: a heartbeat every 8 to 12 seconds, randomized so candidates who start together do not arrive in step, and occasional incidents. Detection runs in each candidate's browser. Setup photos and incident clips are processed in `PROOFLOOP_IMAGE_WORKERS` worker processes (default up to four) so image work does not stall other requests. Size the database pool per replica with `PROOFLOOP_DB_POOL_MAX` (default 8). On one API process with local PostgreSQL and a pool of 20, `scripts/load_proctoring.py` measured 1,000 concurrent candidates starting within 30 seconds with no failed requests: steady-state heartbeats at 24 ms median, 75 ms p95 and 178 ms p99. Repeat the test against staging before a large drive:

```sh
DATABASE_URL=... python -m scripts.load_proctoring --base-url https://staging-api.example --candidates 600 --processes 8
```

For 100 candidates, rehearse with the actual AI and isolated runner quotas, including a cold start, a synchronized submission and an unattended deadline. A successful Retry Scheduler build and repair can require 2,000 isolated case runs across 100 seats before public runs and retries. Reserve email quota for invitations, receipts, summaries and reviewer notifications. Phone notices are grouped by drive and reviewer in five-minute intervals. Every accepted incident remains on the attempt. A setup-only device transfer requires an organizer to verify identity and securely share the replacement QR. The transfer invalidates the old code and browser, preserves the attempt and never extends the event deadline.

### Event runner and score review

The hosted assessment service checks out SHA-256-pinned CPython 3.15.2 and QuickJS-NG 0.18.0 WASI releases. Wasmtime runs each case in a new 128 MiB store with instruction fuel, bounded output, and a parent watchdog. The Python guest sees a read-only standard library. Neither guest inherits host credentials, network access or writable directories. Use standard Python and portable JavaScript. Native modules, Node APIs and third-party packages are unsupported. The original isolated runner remains a provisioning fallback. Check the active backend in the drive setup before opening invitations.

To reproduce on Linux from the project root with the API virtual environment active, run:

```sh
python -m pip install wasmtime==51.0.0
export PROOFLOOP_WASI_DIR="$(mktemp -d)"
bash scripts/install-wasi.sh "$(command -v python)"
python -m unittest discover -s tests -p test_event_runner.py -v
```

Only configure this directory on an instance provisioned for WASI. It takes precedence over Judge0. Keep it private and outside the checkout. Rebuild the trusted runtime on version changes. The default portable deployment continues to use Judge0.

For a scheduled drive, use **Check event setup** to execute the frozen reference solutions and regressions. This does not test external quotas. Budget one AI request per candidate per expected turn, including input and completion tokens. Check per-minute and daily limits. Rehearse with your actual devices and mail provider before the event.

The server records the submission time separately from processing time. Automated test and prompt scores publish without waiting for Laya. Integrity signals involving a counted flag, clipboard, possible phone, additional face, visible materials or explicit escalation hold confirmation separately. Integrity reviews and escalations are independent. Only confirmed scores enter the confirmed average and the confirmed score column. Use Attempt ID to join all three Excel sheets.


### Event controls

Administrators can select GPT-OSS 20B or 120B in **AI settings**. Verify access before scheduling. Optional Groq keys are encrypted per workspace with Fernet. Set a stable, random PROOFLOOP_AI_KEY_SECRET (at least 32 characters) on the API. If omitted, a sufficiently long PROOFLOOP_PROXY_TOKEN supplies the root key. Changing the root requires re-entering workspace keys. Each new attempt keeps its model and credential source. Rotation within that source is immediate. Removal interrupts attempts using a workspace key. Freeze settings during the event.

**Check event setup** validates the model listing and frozen challenges. It cannot establish throughput. Check actual Groq requests and tokens per minute, daily limits, remaining email credits and runner capacity. For 100 simultaneous first prompts of 1,500 tokens each, plan for at least 100 requests and 150,000 tokens in the first minute alone. Stagger check-in if limits are lower. Run an isolated rehearsal with the intended model and quotas before opening registration.

Workspace staff can resolve finished flagged attempts from **Scorecards**. Check the timeline before acting. A signal by itself is not proof of cheating. Clearance releases a completed score. Rejection or a retest excludes the original score without deleting evidence or points. A disqualified attempt cannot be cleared into a passing score. The decision is final, version-checked and recorded with a private reason. Retests reuse the frozen task, issue a separate seven-day invitation and remain linked in reporting. Check delivery or share the replacement invitation manually. Never share the staff workbook with candidates.

### Practice, teams and training

Independent attempts in the public library or personal workspace are camera-free, honor-system practice. They have no official score. Corporate assignments use a separate server-selected path with system checks. Keep PROOFLOOP_PROCTORING enabled in production. Practice feedback links to candidate-only Labs. Personal progress compares matching task, version, model and rubric.

The public /teams page has an illustrative evaluator report and a pilot request form. Only ProofLoop operators can see the requests, mark them contacted or close them. Requests do not create accounts, grant staff privileges or send email. Training reports pair completed learners across the earliest and latest closed non-retest rounds, excluding unresolved attempts and changed models. Changes in challenge settings or overlapping rounds suppress the direct comparison.

See [the isolated placement rehearsal](docs/rehearsal/README.md) for instructions and scope.

### Rubric v3 and score reproducibility

The first prompt is checked against the public challenge vocabulary and explicit public input/output examples before provider use. A structured unrelated request gets clarification. Limited alignment caps individual criteria at half credit. Direct conflicts with recognized numeric, boolean or null examples prompt correction. The check uses English rules and cannot prove semantic correctness or validate arbitrary examples. The tests in tests/test_grounding.py exercise known regressions, privacy and version compatibility. No hidden cases participate in the language checks.

New invitations freeze the scoring version alongside the challenge. Older invitations retain their frozen scoring version, defaulting to v1 for unversioned snapshots. Quality uses the initial build instruction. Improvement uses the strongest distinct follow-up, with ties favoring grounded failure analysis and then debugging. Punctuation-only repeats cannot earn improvement credit across stages. The scale is 0, half, or full credit per anchor. The build and debug suites use weighted pass fractions and compare nested JSON types. The maximum remains 40 + 10 + 30 + 20. Token use and suspected misconduct are reported separately.

Laya assesses the presence of evidence on partial-credit rows. The local worker reads each phase separately and never receives a reference solution, hidden case, previous score or candidate identity. Checks use the pinned checkpoint and binary questions in api/laya_checks.py. A missing or malformed result, uncertain prediction, model timeout or disagreement cannot change points. Signal confidence describes an individual classifier output. It does not estimate whether a candidate is qualified. The rubric uses English patterns and can miss paraphrases. Validate it against independently graded examples from the intended candidate population before using scores as a hiring cutoff.

### Local evidence calibration

The bundled checkpoint uses a versioned logistic calibration layer. It combines the model log odds with a separate explicit language cue for each criterion. The model and calibrated result must agree. Abstentions, unbound answers and review routes remain inconclusive. No classifier outcome changes marks. Other checkpoints use the legacy gate and cannot inherit fitted parameters.

Run `python -m api.benchmark_laya --fit` with the pinned checkpoint installed to reproduce development calibration. The original samples and former holdout are now the development set (40 prompts, 120 checks). Five folds keep each prompt's checks together. The first threshold with at least 30 decisions and 95% development precision among decisions was 0.80. This is a development selection target, not a production guarantee.

Run `python -m api.benchmark_laya` to compare the two gates on the independently authored English blind set. On 36 new prompts with 108 balanced labels the previous gate returned 19 correct, 1 incorrect and 88 abstentions. The calibrated gate returned 64 correct, 7 incorrect and 37 abstentions. Of 33 positive detections, 32 were correct. Six negative detections missed evidence. CI replays the pinned checkpoint outputs in tests/laya_checkpoint_outputs.json. These figures cover all six evidence categories across the two phases. Live scoring requests only the partial-credit subset. Collect a separate, independently labeled dataset before relying on this signal for hiring. No candidate records were used for fitting.

### Provider recovery

Groq rate limits are tracked per process, key digest and model. The first request after cooldown probes availability. Multiple API replicas can each probe once. The candidate browser backs off with jitter, preserves the original request ID and retries up to three short prompt rate limits. Longer waits retain the draft and expose the cooldown. A failed operation retries lock cleanup against the current database revision. Avoid sizing events on retries alone. Check provider quotas before launch.

### Redis

Compose provides a private memory-only Redis. The hosted API can start a pinned Redis executable on a private Unix socket. Configure REDIS_URL to use a shared service, with TLS for remote connections. Use the same random PROOFLOOP_CACHE_SECRET (32+ characters) on workers and the API. Otherwise a long proxy secret or process-specific key is used. A key rotation causes cache misses. Database credentials, candidate secrets and timers never come from Redis.

* Public test results are reused for 120 seconds within one attempt, revision, stage, runtime and case list. Execution errors bypass storage. Final submissions and hidden cases always execute.
* Authorized terminal scorecard lists use a 60-second encrypted cache. Each request checks workspace role and the current record IDs, revisions and grouping in SQL first. Exports always read the database.
* Local evidence checks reuse identical inputs for 15 minutes within the same workspace or independent attempt. Redis keys are HMACs. Values use authenticated encryption. A cache failure triggers a short bypass and ordinary processing continues.

Each API process admits up to 12 Redis operations. Excess requests bypass Redis immediately. Each call waits at most 250 ms for I/O, including connection setup. Timeouts and transport failures pause requests for 2 seconds, doubling up to 60 seconds. One probe per process can resume service. Corrupt or expired ciphertext affects only the corresponding entry.

Operations → Assessment services shows the current API process and database-wide submission and rubric queue counts. Laya starts on demand. A failed prediction stops the worker and pauses restarts for 5 to 60 seconds. Background evidence jobs get three attempts and yield to submissions. With assessment workers enabled, the published score is available independently of these checks. A persistent backlog warrants checking checkpoint availability, memory pressure and worker logs. Redis bypass increases database and runner load, so rehearse peak traffic with caching disabled as well.

Use `GET /health` on the API to check the cache state. Run integration tests with REDIS_URL set to a disposable Redis instance.

### Assessment start and runner readiness

The API starts warming the isolated workers during startup. Check the ready and snapshot counts against the total in `/api/health` → `runner_warm` before a large event. Each Python case runs in a new WebAssembly instance with fresh host resources and its own memory and compute limits. The pinned Python runtime can restore a clean interpreter initialized before candidate code. Output is unbuffered and the instance is discarded after the harness returns, without running Python shutdown hooks. No submission or score is cached by this optimization. Unknown runtime digests or failed snapshot self-tests use the ordinary runner. Set `PROOFLOOP_WASI_SNAPSHOT=0` and restart to disable snapshots.

On Supabase, the event warmup job in `scripts/supabase-notifications.sql` requests the health endpoint about 17 and 2 minutes before scheduled placement drives. It uses the existing application origin in Vault and only checks opening times. No request is sent outside these windows. Unscheduled sessions can still experience a cold start. See [rehearsal results](docs/rehearsal/README.md) for the measured load and limitations.
