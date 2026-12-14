# 100-candidate placement rehearsal

## Scope

On 14 December 2026, an organizer uploaded a synthetic XLSX roster through the API, assigning Retry Scheduler to 100 isolated HTTP clients in a single placement drive. The run used the organization path because independent practice skips proctoring. One client also opened setup before the start and received no test cases. Each client resumed the same attempt, submitted fixture room and desk photos and received a full 1,200-second assessment after setup.

The API, client, PostgreSQL 19.0 and Redis 6.2.14 shared a Linux host with a two-CPU quota and 8 GiB memory limit. Other tasks ran on the host concurrently. Uvicorn used one process with four grading threads, three case slots and two WASI workers. Each test ran in a fresh Wasmtime 51 instance with Python 3.15.2. The API, database and cache used private Unix sockets. Email was disabled.

The provider fixture waited 250 ms per call, returned one 429 response and supplied deterministic proposals with 600 simulated tokens each. The application enforced its own cooldown. Prompt retries used the same request ID, observed Retry-After and added a stagger. Each successful prompt was replayed to verify token accounting. Public runs allowed up to five tries on 503. Submissions were replayed with the same request ID and revision. The organizer polled the drive report until grading finished. Clients refreshed proctor passes during public tests and build grading. They stopped refreshing after final submission.

The expected result for each client was eight passing build cases. Each follow-up attached the failing public “Due now” case. For every tenth client, the simulated provider returned an incorrect repair that converted zero to None. Those repairs should pass five of eight debug cases, worth 12.5 of 20. All other clients should pass eight of eight. Both prompts target full rubric credit, so expected total scores are 92.5 and 100.

## Repeat locally

Use a non-root Linux account with Python 3.12, the project dependencies, Pillow, wasmtime 51, PostgreSQL tools (initdb, pg_ctl and postgres), and redis-server on PATH. Prepare the WASI runtime once with the repository installer. Its initial downloads require network access. The rehearsal itself needs only local sockets.

```bash
source .venv/bin/activate
export PROOFLOOP_WASI_DIR="$HOME/.local/share/proofloop-wasi"
bash scripts/install-wasi.sh "$(command -v python)"
bash docs/rehearsal/run.sh 100
```

The wrapper creates a private temporary database and cache, starts the API with a clean environment, and removes the temporary directory on exit. No account, database URL, API key or deployment is required. The default size is 100. Use 3 for a quick smoke test. Each burst prints the distribution of final HTTP statuses and median, p95 and maximum elapsed milliseconds. Failed assertions exit nonzero.

## Limits

This exercise tests API concurrency, durable grading, replay handling and score consistency for one Python challenge. It excludes browser resource usage, device detection accuracy, incident review, the web proxy, WAN latency, hosted quotas, real provider performance, email delivery and ambiguous Laya evidence. The HTTP harness has its own retry policy. These timings alone cannot establish production capacity.

## Observed results on December 14

Both 100-client runs finished with 90 scores of 100 and 10 scores of 92.5. Each attempt received the full 20 minutes. Each client used two successful fixture calls and 1,200 simulated tokens. All 100 candidate totals matched evaluator records and the exported workbook, with 200 token and 600 rubric rows.

In the rerun with revision-bound public requests, public test latency including retry waits was 18.45 s median, 35.37 s p95 and 36.59 s maximum. The client harness retried 18 public requests on HTTP 503. The first run had 108 retries. The simultaneous build and debug submissions were accepted within 1.16 s and 0.67 s respectively in the rerun. The last observed completed build and debug grading batches took 97.93 s and 71.97 s including polling. Machine contention varied between runs, so the timings do not isolate the effect of retries.

The synchronized bursts are too slow to recommend this two-CPU allocation for a high-stakes event. Provision additional isolated runner capacity or stagger groups. Measure with real provider quotas and actual browsers before promising a response time.

## Follow-up with clean Python snapshots

On the same two-CPU allocation, 100 synchronized clients submitted distinct Python source (a per-client comment prevents identical submissions). Public requests returned 100 successful responses with no retries. Median latency was 2.47 s, p95 was 4.14 s and the maximum was 4.30 s. Build and debug submission acknowledgements took at most 1.13 s and 1.06 s. All build grades were visible within 12.55 s and debug grades within 12.25 s including polling. Candidate totals again matched all evaluator and workbook rows, including the ten deliberately incomplete repairs.

This measures the local HTTP, PostgreSQL, Redis and WASI path with a fixture replacing the model provider. It does not measure production network latency, camera processing, live provider quotas or JavaScript performance. Repeat the run for a different challenge mix or deployment size.
