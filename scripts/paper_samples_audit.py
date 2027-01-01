#!/usr/bin/env python3
"""Offline audit of the accumulated autonomous paper sample journal.

Reads ``LD_PAPER_SAMPLES`` (default ``var/paper_samples.jsonl``), verifies
JSON validity, required fields and seq continuity, prints the aggregate
summary and exits non-zero on corruption. Never modifies the journal and
makes no network calls.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from liquidity_desk.trading import paper_samples  # noqa: E402


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else paper_samples.DEFAULT_PATH
    summary = paper_samples.summary(path=path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary.get("exists") is False:
        print("Журнал ещё не создан (файла нет) — появится после первого paper-тика.")
        return 0
    if not summary["integrity"]["ok"]:
        issues = summary["integrity"].get("issue_count", 0)
        print(f"AUDIT FAILED: sample journal integrity issues ({issues})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
