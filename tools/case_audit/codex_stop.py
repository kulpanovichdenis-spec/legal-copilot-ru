"""Codex Stop hook: backfill completed turn usage into explicitly bound cases.

Codex passes hook input as JSON on stdin (``session_id``, ``turn_id`` …); it does
not substitute ``${session_id}`` in the hook command. Before 2026-11-26 the hook
relied on such placeholders, got garbage, and silently exited 0 — no usage was
ever imported. CLI arguments remain only as a manual override.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.case_audit.ledger import CODEX_ID_RE, import_codex_turn  # noqa: E402

BINDINGS = ROOT / "workflow" / "_case_audit_bindings"


def hook_input() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.buffer.read()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def import_binding(binding: Path, session_id: str, turn_id: str, *, current: bool,
                   workflow: Path | None = None,
                   sessions_root: Path | None = None) -> tuple[int, list[str]]:
    """Import one bound turn into every case it is bound to.

    The current turn is imported even before Codex records ``task_complete``
    (Stop fires first); earlier turns of the session are caught up only when
    complete. Re-import is idempotent by request_id.
    """
    workflow = (workflow or ROOT / "workflow").resolve()
    imported = 0
    failures = []
    for line in binding.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        relative = binding.name
        try:
            relative = json.loads(line)["case"]
            task = (workflow / relative).resolve()
            if not task.is_relative_to(workflow):
                raise ValueError("case вне workflow")
            imported += import_codex_turn(task, session_id, turn_id, sessions_root=sessions_root,
                                          require_complete=not current)
        except ValueError as exc:
            if not current and "не завершён" in str(exc):
                continue
            failures.append(f"{relative}: {exc}")
        except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            failures.append(f"{relative}: {exc}")
    return imported, failures


def run_session(session_id: str, turn_id: str | None, *, bindings: Path = BINDINGS,
                workflow: Path | None = None,
                sessions_root: Path | None = None) -> tuple[int, list[str]]:
    folder = bindings / session_id
    if not folder.is_dir():
        return 0, []
    total = 0
    failures: list[str] = []
    for binding in sorted(folder.glob("*.jsonl")):
        bound_turn = binding.stem
        if not CODEX_ID_RE.fullmatch(bound_turn):
            continue
        count, errors = import_binding(binding, session_id, bound_turn, current=bound_turn == turn_id,
                                       workflow=workflow, sessions_root=sessions_root)
        total += count
        failures += errors
    return total, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session-id", help="ручной запуск; хук берёт значение из stdin")
    parser.add_argument("--turn-id", help="ручной запуск; хук берёт значение из stdin")
    parser.add_argument("--backfill", action="store_true",
                        help="догнать все привязанные завершённые turn всех сессий")
    args = parser.parse_args(argv)
    if args.backfill:
        total = 0
        failures: list[str] = []
        for folder in sorted(BINDINGS.glob("*")) if BINDINGS.is_dir() else []:
            if folder.is_dir() and CODEX_ID_RE.fullmatch(folder.name):
                count, errors = run_session(folder.name, None)
                total += count
                failures += errors
        print(f"case-audit: импортировано запросов {total}")
        for failure in failures:
            print("case-audit: " + failure, file=sys.stderr)
        return 0
    payload = hook_input() if not (args.session_id and args.turn_id) else {}
    session_id = args.session_id or payload.get("session_id") or ""
    turn_id = args.turn_id or payload.get("turn_id") or ""
    if not CODEX_ID_RE.fullmatch(str(session_id)) or not CODEX_ID_RE.fullmatch(str(turn_id)):
        return 0
    _, failures = run_session(session_id, turn_id)
    if failures:
        print("case-audit: " + "; ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
