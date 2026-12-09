"""Print the test coverage per module and fail below the quality scale's minimum.

Every module needs more than 95 % (rule test-coverage), the config flow 100 %
(rule config-flow-test-coverage). Reads the JSON report of pytest-cov.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

MINIMUM = 95.0
REQUIRED = {"config_flow.py": 100.0}


def main(report: str) -> int:
    data = json.loads(Path(report).read_text(encoding="utf-8"))
    failed = False
    for path, info in sorted(data["files"].items()):
        covered = info["summary"]["percent_covered"]
        required = REQUIRED.get(Path(path).name, MINIMUM)
        ok = covered >= required
        failed |= not ok
        print(f"{'ok  ' if ok else 'FAIL'} {covered:6.2f} % (needs {required:.0f} %)  {path}")
    total = data["totals"]["percent_covered"]
    failed |= total < MINIMUM
    print(f"Total coverage: {total:.2f} %")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "coverage.json"))
