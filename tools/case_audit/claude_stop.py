"""Claude Code Stop hook: import usage of a session bound to a case via bind-claude.

Claude Code passes hook input as JSON on stdin (``session_id``, ``transcript_path`` …).
Unbound sessions are ignored. ``--backfill`` re-imports every bound session whose journal
is still on disk; re-import is idempotent by request_id.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.case_audit.claude_code import BINDINGS, SESSION_RE, import_session  # noqa: E402


def hook_input() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.buffer.read()
    try:
        data = json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session-id", help="ручной запуск; хук берёт значение из stdin")
    parser.add_argument("--backfill", action="store_true", help="догнать все привязанные сессии")
    args = parser.parse_args(argv)
    if args.backfill:
        total, failures = 0, []
        for path in sorted(BINDINGS.glob("*.jsonl")) if BINDINGS.is_dir() else []:
            if SESSION_RE.fullmatch(path.stem):
                count, errors = import_session(path.stem)
                total += count
                failures += errors
        print(f"case-audit: импортировано запросов Claude Code {total}")
        for failure in failures:
            print("case-audit: " + failure, file=sys.stderr)
        return 0
    session_id = args.session_id or hook_input().get("session_id") or ""
    if not SESSION_RE.fullmatch(str(session_id)):
        return 0
    _, failures = import_session(session_id)
    if failures:
        # Non-blocking: exit 1 shows the problem without stopping the agent.
        print("case-audit: " + "; ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
