"""UUID-only controller for the fixed M13d synthetic acceptance database."""

from __future__ import annotations

import argparse
import json
import sys
from uuid import UUID

from autonomous_ai.autonomy import autonomy_status, request_autonomy_control
from autonomous_ai.goals import GoalManager
from autonomous_ai.store import SQLiteStore
from autonomous_ai.synthetic_acceptance import acceptance_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "stop", "snapshot"))
    parser.add_argument("acceptance_id")
    args = parser.parse_args(argv)
    try:
        parsed = UUID(args.acceptance_id)
    except (ValueError, TypeError, AttributeError):
        parser.error("acceptance_id must be a lowercase canonical UUID")
    if str(parsed) != args.acceptance_id:
        parser.error("acceptance_id must be a lowercase canonical UUID")

    root = acceptance_root(args.acceptance_id)
    database = root / "autonomy.sqlite3"
    if not database.is_file() or not (root / "database-initialized").is_file():
        parser.error("synthetic acceptance database is not initialized")
    with SQLiteStore(database) as store:
        if args.action == "stop":
            result = request_autonomy_control(
                store, "stop", source="m13d_windows_logon_controller")
        else:
            result = autonomy_status(store)
            if args.action == "snapshot":
                result["goals"] = [
                    {"goal_id": goal.goal_id, "status": goal.status.value,
                     "max_cycles": goal.max_cycles, "max_tool_calls": goal.max_tool_calls,
                     "tool_calls_used": goal.tool_calls_used}
                    for goal in GoalManager(store).list()]
                result["event_count"] = len(store.list_events(after_sequence=0, limit=1_000_000))
    print(json.dumps(result, sort_keys=True, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
