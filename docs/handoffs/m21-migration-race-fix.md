# M21 integration fix: concurrent schema migration — 2026-11-03

Bounded fix for the controller-reproduced `table skills already exists` during two concurrent initial opens. Read M21_MIGRATION_RACE_APPROVAL.md. Only `autonomous_ai/store.py`, `tests/test_store.py`, and this handoff were changed in this assignment. Pre-existing dirty store/event/state additions were preserved. No production database or service was opened or changed.

## Change and interfaces

The initial version inspection is now a read-only fast path only for an already-current v3 database. Any possible upgrade obtains `BEGIN IMMEDIATE`, then rechecks both `user_version` and legacy table detection under that lock. All required schema versions commit in the same transaction. Fixed DDL statements execute individually; `executescript` is not used because its implicit commit would release the migration lock. The fixed scripts contain no semicolons inside SQL literals.

On any constructor initialization failure, including migration failure, the opened connection is closed before the exception propagates. Existing timeout/WAL settings, schema version 3, legacy-v0 adoption and v1/v2/v3 table/data contracts are unchanged. No public state/event API changed, no schema bump/rebuild/drop, and no IF NOT EXISTS masking.

## Verification

- `python -m unittest tests.test_store -v` — 17 passed on Windows/Python 3.15.
- Deterministic regression uses two spawned processes and a barrier holding both cached initial `user_version=0` snapshots before either can proceed. Their separate connections must recheck under the migration lock; both successfully append events and the final database passes integrity_check. No timing sleeps establish the race.
- Existing legacy-v0 and v2 upgrade cases pass. Added v1 event/state preservation, current-v3 no-write-lock trace, incompatible late v0/v1 schema collision with complete schema/version/data rollback, future-v4 unchanged rejection, and direct assertions that failed constructor connections are closed.
- During initial fixture execution, raw sqlite context managers left their handles open on Windows; fixtures now explicitly close those connections. The corrected complete focused run passes.
- Final compilation and scoped whitespace review are recorded in delivery. No broad test suite was run by this assignment.

## Remaining integration and limitations

Controller should rerun the specific autonomy/Stage 1 integration group that exposed this race. The deterministic regression targets schema migration, not arbitrary filesystem failure or WAL setup contention; existing busy timeout remains five seconds. No new architecture approval or caller changes are required.
