"""Fixed subprocess fixture for exercising the PowerShell controller timeout."""

from __future__ import annotations

import json
import sys
import time


def main() -> int:
    action, acceptance_id = sys.argv[1:3]
    if action == "snapshot":
        time.sleep(30)
        return 0
    if action == "status":
        if acceptance_id == "b1b2f170-0000-4000-8000-000000000002":
            print('{"padding":"' + ("x" * 270000) + '"}')
            return 0
        print(json.dumps({"action": action, "acceptance_id": acceptance_id}))
        return 0
    if action == "stop":
        print("not-json")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
