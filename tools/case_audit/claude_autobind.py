"""Claude Code PostToolUse hook: bind the session to the case whose folder it changes.

The Stop hook (``claude_stop.py``) imports usage only for sessions bound with ``bind-claude``.
Binding used to depend on the agent remembering the command at the start of work; long
sessions, sessions started before the rule and switches between cases were missed. This hook
binds automatically:

- Write / Edit / NotebookEdit: the file path;
- Bash / PowerShell: the command text, only if it names exactly one case folder and does not
  start with a read-only command (cat, grep, ls …) — reading another case for experience must
  not move the attribution.

A case is a direct subfolder of ``workflow/`` whose name does not start with ``_`` (service
folders and anonymizer projects are excluded). Nothing happens if the latest binding of the
session already points to that case. The hook never blocks the tool: any problem → exit 0.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.case_audit.claude_code import BINDINGS, SESSION_RE, bind, bindings_for  # noqa: E402

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
READ_ONLY = re.compile(r"^\s*(cat|head|tail|sed\s+-n|grep|rg|ls|dir|find|wc|Get-Content|Get-ChildItem|Select-String)\b",
                       re.I)
CASE_IN_TEXT = re.compile(r"workflow[\\/]+([^\\/\"'\r\n]+?)(?=[\\/\"'\r\n]|$)")


def case_of_path(path: str, workflow: Path) -> str | None:
    try:
        rel = Path(path).resolve().relative_to(workflow.resolve())
    except (ValueError, OSError):
        return None
    if len(rel.parts) < 2:  # the file is the folder itself or a file in workflow/ root
        return None
    name = rel.parts[0]
    return name if not name.startswith("_") and (workflow / name).is_dir() else None


def cases_in_command(command: str, workflow: Path) -> set[str]:
    found = set()
    for name in CASE_IN_TEXT.findall(command):
        name = name.strip()
        if name and not name.startswith("_") and (workflow / name).is_dir():
            found.add(name)
    return found


def target_case(payload: dict, workflow: Path) -> str | None:
    tool = payload.get("tool_name") or ""
    args = payload.get("tool_input") or {}
    if tool in WRITE_TOOLS:
        path = args.get("file_path") or args.get("notebook_path") or ""
        return case_of_path(path, workflow) if path else None
    if tool in SHELL_TOOLS:
        command = str(args.get("command") or "")
        if READ_ONLY.match(command):
            return None
        cases = cases_in_command(command, workflow)
        return next(iter(cases)) if len(cases) == 1 else None
    return None


def autobind(payload: dict, *, workflow: Path | None = None, bindings: Path = BINDINGS,
             projects_root: Path | None = None) -> str | None:
    """Return the case name if a new binding was made, else None."""
    workflow = workflow or ROOT / "workflow"
    session_id = str(payload.get("session_id") or "")
    if not SESSION_RE.fullmatch(session_id):
        return None
    case = target_case(payload, workflow)
    if not case:
        return None
    current = bindings_for(session_id, bindings)
    if current and current[-1]["case"] == case:
        return None
    bind(workflow / case, session_id, bindings=bindings, projects_root=projects_root, workflow=workflow)
    return case


def main() -> int:
    try:
        raw = sys.stdin.buffer.read() if sys.stdin is not None else b""
        payload = json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
        case = autobind(payload if isinstance(payload, dict) else {})
    except Exception as exc:  # noqa: BLE001 — a hook must never break the tool call
        print(f"case-audit autobind: {exc}", file=sys.stderr)
        return 0
    if case:
        print(json.dumps({"systemMessage": f"Учёт стоимости: сессия привязана к делу «{case}»"},
                         ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
