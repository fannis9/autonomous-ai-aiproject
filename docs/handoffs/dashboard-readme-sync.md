# Handoff: Dashboard README synchronization

- Date: 2026-10-30
- Owner/module: 01 — Architecture and standards
- Status: **complete — documentation-only update**

## Scope and files

Updated `README.md` to match the accepted current working-tree Dashboard boundary and regression baseline. Created this handoff. No code, interface contract, tests, or frozen release evidence was changed.

## Recorded facts

- Current working-tree verification baseline: 178 unit tests, Dashboard 18 tests, P8 8/8.
- v0.1.0 remains frozen at its separately recorded historical evidence; the current counts are not attributed to the frozen release.
- The Dashboard run command and loopback URL remain documented.
- Monitoring is read-only. Checked goal controls cover create/pause/cancel/due-wake; create requires a server-signed 60-second confirmation. Checked lifecycle controls cover pause/resume/stop with exact `STOP <run_id>` confirmation.
- Goal and lifecycle receipt lookups are fixed to their respective namespaces.
- Autonomy/model start, scheduler, supervisor, candidate, tool, arbitrary shell/path, and B1/B2 actions are not exposed. Snapshot descriptions state the database filesystem path is not exposed.

## Verification actually performed

- `git diff --check` — passed.
- Reviewed the complete README diff, including all surrounding sections.
- No tests were run; this was documentation-only work.

## Known limits

The test/P8 counts are recorded from the accepted integration review, not rerun for this README edit. Existing unrelated README changes in the working tree were preserved.

## Saveable summary

README now distinguishes the current 178/18/P8 8/8 working-tree baseline from frozen v0.1 evidence, retains the Dashboard launch instructions, describes only accepted monitoring and checked controls, lists the fixed receipt namespaces, and explicitly states the Dashboard deny boundary.
