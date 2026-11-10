# Handoff: M13d formal service soak integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: delivered

## Goal and scope

Independently review the authorized 3,600-second formal synthetic service soak and, only after its pass, rerun the full unittest suite and P8 evaluator. The soak used synthetic no-external-I/O collaborators on this Windows 11 / Python 3.12.14 host. Evidence is limited to the service fixtures and acceptance criteria described below. No implementation or test source was changed. Existing worktree modifications were preserved.

## Modified files

- Created `work/m13d-service-soak-formal-20261029-a/` with the harness report, raw samples, child telemetry, and SQLite evidence.
- Created only this handoff under `docs/handoffs/` for the review.
- P8 wrote its report to the system temporary directory, outside the repository.

## Formal soak

Command:

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts/soak_autonomy_services.py --stage formal --duration-seconds 3600 --thresholds work/m13d-service-soak-calibration-20261029-a/thresholds.json --evidence-dir work/m13d-service-soak-formal-20261029-a --report work/m13d-service-soak-formal-20261029-a/report.json --samples work/m13d-service-soak-formal-20261029-a/samples.jsonl --child-telemetry work/m13d-service-soak-formal-20261029-a/child-telemetry.jsonl --database work/m13d-service-soak-formal-20261029-a/soak.sqlite3
```

**Passed**, exit code 0. Parent duration was 3,606.797 seconds; child duration was 3,606.750 seconds; shutdown took 3.563 seconds. The harness reported 359 raw samples through elapsed 3,603.187 seconds, 363 child telemetry records, no telemetry errors, and no failure. The final sample gap was at most 10.218 seconds and maximum reported child telemetry age was 9.996 seconds.

### Sampling-count deviation and disposition

The plan's nominal cadence note expects at least 361 regular samples across an hour, plus pause/resume and final samples. The report contains 359 parent samples, so the nominal count was **not** reached and is not claimed as achieved. This is a non-blocking cadence-count deviation, not a continuity-gate failure: the frozen formal threshold defines continuity through a maximum parent sample gap of 30 seconds, while the observed maximum gap was 10.218 seconds; the samples extend through 3,603.187 seconds, and parent and child monotonic durations both exceed 3,600 seconds. The report passed its continuity checks with no telemetry errors or host-suspend indication. The available evidence is consistent with the initial sample being at elapsed zero and scheduling/collection overhead reducing the total cadence count; that cause is an interpretation, not directly measured. No threshold was changed, no hour was rerun, and the finding should remain recorded as a shortfall from the nominal sample-count expectation.

The frozen threshold file SHA-256 was `28ef642686f9397d8635fa99d2f3317a4dcfdac2f0cf4d79cf344b61881fdb9c`, matching the hash recorded in the report and independently recomputed from the file. Relative drift passed all five checks: Python median delta, working-set median delta, Python slope, working-set slope, and thread growth. Observed Python slope was 198.74 bytes/minute; working-set slope was 1,024.82 bytes/minute. Peak working set was 35,155,968 bytes; peak SQLite total was 5,189,184 bytes; peak event count was 3,616; peak state count was 13; peak OS/Python thread counts were 10/7; peak one-core CPU was 2.03%.

Pause state was observed at about 1,206.89 seconds, with autonomy, supervisor, and scheduler paused. Resume was observed at about 1,237.23 seconds, with autonomy running, supervisor resumed, and scheduler idle. The database recorded one scheduler goal dispatch and one processed supervisor event; interpreter calls were one. Launcher, model, network, tool, desktop, script, and cloud counters were all zero. The model-health worker reported healthy with restart disabled and zero restarts. All workers returned stopped; final autonomy, supervisor, and scheduler lease owners were null. An independent read-only SQLite integrity check returned `ok`.

## Regression and P8 verification

Using the same Python 3.12.14 interpreter:

1. `-m unittest discover -s tests -v` — **passed**, exit code 0; **143 tests ran, 143 passed, 0 failures, 0 errors**.
2. `-m autonomous_ai evaluate --report C:\Users\Cypress\AppData\Local\Temp\aiproject-m13d-formal-p8-a91de0e94ef040f490446dca556a6cfb.json` — **passed**, exit code 0; **8/8 tasks**. Task success 1.0; P95 latency 0.058369 seconds; memory recall 1.0; memory precision 0.5; source accuracy 1.0; recovery accuracy 1.0; duplicate actions 0; all seven gates true. Model cost is `null` (unmeasured).
3. `git diff --check` — exit code 0; no whitespace errors. Git emitted line-ending conversion notices for pre-existing modified tracked files.

## Gate conclusion and limits

The formal synthetic soak met its frozen duration, max-gap continuity, resource, drift, pause/resume, no-external-effect, deduplication, and clean-stop criteria, with the nominal sample-count deviation described above. The subsequent full regression and P8 gates also passed. This supports only the specified synthetic fixture run on this host. It does not establish real desktop/UIA, live model, network/cloud, tool/action, launcher/script, external side-effect recovery, login startup, power-loss, corruption, broad compatibility, production, GPU, or multi-day behavior. P8 is deterministic and does not measure model cost. **M13d remains open** pending separate operational and deployment acceptance; this handoff does not claim overall M13d completion.

## Recommended next step

Retain the report, raw samples, child telemetry, database, frozen thresholds, and this review as the formal synthetic soak evidence. Continue with a separately scoped M13d acceptance task for any operational or deployment claims.
