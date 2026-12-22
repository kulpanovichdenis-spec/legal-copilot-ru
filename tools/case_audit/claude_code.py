"""Claude Code usage: bind a session to a case and import per-request token counts.

Source: the local Claude Code session journal ``~/.claude/projects/<project>/<session>.jsonl``
and its subagents ``<session>/subagents/*.jsonl``. Only the ``usage`` counters of assistant
rows are read; the transcript text is never copied into the case. One API request can be
written as several rows (one per content block) with identical usage, so rows are
deduplicated by ``requestId``.

Binding: ``python -m tools.case_audit bind-claude --case workflow/<task>`` records the moment
of binding. A request belongs to the case bound most recently before it; requests made before
the first binding are not attributed to any case.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path

from tools.case_audit.ledger import CODEX_ID_RE, ROOT, append, records, sync


def title_hint(case: str) -> str:
    """Reminder for the agent: the chat is named after the case folder (CLAUDE.md)."""
    return (f"Имя чата: если этот чат посвящён делу «{case}», назвать его точно как папку дела "
            "(set_session_title, session_id «self»). Не переименовывать, если имя уже такое, название "
            "дал сам юрист или правка в деле попутная.")


SESSION_RE = CODEX_ID_RE
BINDINGS = ROOT / "workflow" / "_case_audit_bindings" / "claude"
PROJECTS_ROOT = Path.home() / ".claude" / "projects"
PRICING_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICING_CHECKED_AT = "2026-11-26T00:00:00Z"
HAIKU_55_THRESHOLD = 100_000

# Standard first-party Claude API rates, USD per million tokens, read from PRICING_URL on
# 2026-11-26. Categories: base input, 5-minute cache write, 1-hour cache write, cache hit, output.
# Not covered here and therefore not priced: fast mode, inference_geo "us" (x1.1), batch.
_RATES = {
    "claude-fable-5-2": ("8", "10", "16", "0.20", "40"),
    "claude-opus-5-5": ("4", "5", "8", "0.20", "20"),
    "claude-opus-5": ("5", "6.25", "10", "0.50", "25"),
    "claude-opus-4-8": ("5", "6.25", "10", "0.50", "25"),
    "claude-sonnet-5-5": ("2", "2.50", "4", "0.10", "10"),
    "claude-sonnet-5": ("2", "2.50", "4", "0.20", "10"),
    "claude-sonnet-4-6": ("3", "3.75", "6", "0.30", "15"),
    "claude-haiku-4-5": ("1", "1.25", "2", "0.10", "5"),
}
_HAIKU_55 = {"short": ("0.10", "0.125", "0.20", "0.01", "0.50"),
             "long": ("0.50", "0.625", "1", "0.05", "2.50")}
_CATEGORIES = ("input_uncached", "input_cache_write_5m", "input_cache_write_1h", "input_cached", "output")


def pricing_for(model: str, *, prompt_tokens: int) -> dict | None:
    if model == "claude-haiku-5-5":
        rates = _HAIKU_55["long" if prompt_tokens > HAIKU_55_THRESHOLD else "short"]
        basis = f"Claude Haiku 5.5, prompt {'over' if prompt_tokens > HAIKU_55_THRESHOLD else 'up to'} 100,000 tokens"
    elif model in _RATES:
        rates = _RATES[model]
        basis = "Claude API standard rates"
    else:
        return None
    return {"provider": "anthropic", "model": model, "service_tier": "standard", "currency": "USD",
            "checked_at": PRICING_CHECKED_AT, "source_url": PRICING_URL,
            "basis": f"{basis}; global inference, standard speed; not a subscription charge",
            "per_million": dict(zip(_CATEGORIES, rates))}


def transcript_files(session_id: str, projects_root: Path | None = None) -> list[Path]:
    if not SESSION_RE.fullmatch(session_id):
        raise ValueError("Некорректный Claude Code session_id")
    root = projects_root or PROJECTS_ROOT
    mains = list(root.glob(f"*/{session_id}.jsonl"))
    if len(mains) != 1:
        raise ValueError(f"Журнал сессии Claude Code не найден однозначно: {len(mains)}")
    return [mains[0], *sorted((mains[0].parent / session_id / "subagents").glob("*.jsonl"))]


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def read_session_usage(session_id: str, projects_root: Path | None = None) -> list[dict]:
    found: dict[str, dict] = {}
    for path in transcript_files(session_id, projects_root):
        subagent = path.parent.name == "subagents"
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"assistant"' not in raw or '"usage"' not in raw:
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if row.get("type") != "assistant":
                continue
            message = row.get("message") or {}
            usage = message.get("usage") or {}
            model = message.get("model") or ""
            request_id = row.get("requestId") or message.get("id")
            if not usage or not request_id or not row.get("timestamp") or model.startswith("<"):
                continue
            if not any(usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                "cache_creation_input_tokens")):
                continue
            found.setdefault(request_id, {"request_id": request_id, "timestamp": row["timestamp"],
                                          "model": model, "usage": usage, "subagent": subagent,
                                          "source": path.name})
    return sorted(found.values(), key=lambda x: (x["timestamp"], x["request_id"]))


def usage_event(item: dict, session_id: str) -> dict:
    raw = item["usage"]
    tokens = {"input_uncached": int(raw.get("input_tokens") or 0)}
    written = int(raw.get("cache_creation_input_tokens") or 0)
    split = raw.get("cache_creation")
    if isinstance(split, dict):
        w5 = int(split.get("ephemeral_5m_input_tokens") or 0)
        w1 = int(split.get("ephemeral_1h_input_tokens") or 0)
        tokens["input_cache_write_5m"] = w5
        tokens["input_cache_write_1h"] = w1
        if written > w5 + w1:
            tokens["input_cache_write_unknown_ttl"] = written - w5 - w1
    elif written:
        tokens["input_cache_write_unknown_ttl"] = written
    tokens["input_cached"] = int(raw.get("cache_read_input_tokens") or 0)
    tokens["output"] = int(raw.get("output_tokens") or 0)
    tier = raw.get("service_tier") or "unknown"
    details = {"thinking_output_tokens": int(((raw.get("output_tokens_details") or {}).get("thinking_tokens")) or 0),
               "speed": raw.get("speed"), "inference_geo": raw.get("inference_geo"),
               "server_tool_use": raw.get("server_tool_use") or {}, "subagent": item["subagent"]}
    data = {"summary": "Фактический расход запроса Claude Code" + (" (субагент)" if item["subagent"] else ""),
            "provider": "anthropic", "model": item["model"], "request_id": f"claude:{item['request_id']}",
            "service_tier": tier,
            "usage_source": f"local-claude-code-transcript {session_id}/{item['source']}",
            "occurred_at": item["timestamp"], "tokens": tokens, "token_details": details}
    standard = (tier == "standard" and raw.get("speed") in (None, "standard")
                and raw.get("inference_geo") in (None, "global", "not_available")
                and "input_cache_write_unknown_ttl" not in tokens)
    iteration_models = {x.get("model") for x in raw.get("iterations") or [] if x.get("model")}
    if standard and iteration_models <= {item["model"]}:
        prompt = sum(v for k, v in tokens.items() if k != "output")
        pricing = pricing_for(item["model"], prompt_tokens=prompt)
        if pricing:
            data["pricing"] = pricing
    return data


def _binding_file(session_id: str, bindings: Path) -> Path:
    if not SESSION_RE.fullmatch(session_id):
        raise ValueError("Некорректный Claude Code session_id")
    return bindings / f"{session_id}.jsonl"


def bindings_for(session_id: str, bindings: Path = BINDINGS) -> list[dict]:
    path = _binding_file(session_id, bindings)
    if not path.exists():
        return []
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sorted(items, key=lambda x: x["bound_at"])


def bind(task: Path, session_id: str | None = None, *, bound_at: str | None = None,
         bindings: Path = BINDINGS, projects_root: Path | None = None,
         workflow: Path | None = None) -> dict:
    session_id = session_id or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if not SESSION_RE.fullmatch(session_id):
        raise ValueError("CLAUDE_CODE_SESSION_ID недоступен: команду нужно запускать из сессии Claude Code")
    workflow = (workflow or ROOT / "workflow").resolve()
    relative = task.resolve().relative_to(workflow).as_posix()
    bound_at = bound_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        seen = read_session_usage(session_id, projects_root)
        model = seen[-1]["model"] if seen else "unknown"
    except ValueError:
        model = "unknown"
    settings = {key: os.environ[env] for key, env in (("effort", "CLAUDE_EFFORT"),
                                                      ("entrypoint", "CLAUDE_CODE_ENTRYPOINT"))
                if os.environ.get(env)}
    event = append(task, "run", {"summary": "Запуск Claude Code", "runner": "claude-code",
                                 "provider": "anthropic", "model": model, "usage_status": "pending",
                                 "settings": settings,
                                 "implementation": {"claude_code_version": os.environ.get("AI_AGENT", "unknown")},
                                 "claude_session_id": session_id, "bound_at": bound_at},
                   actor="claude-bind", run_id=f"claude:{session_id}",
                   event_id=f"claude-run:{session_id}:{relative}:{bound_at}")
    path = _binding_file(session_id, bindings)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"case": relative, "bound_at": bound_at}, ensure_ascii=False) + "\n")
    sync(task)
    return event


def import_session(session_id: str, *, bindings: Path = BINDINGS, projects_root: Path | None = None,
                   workflow: Path | None = None) -> tuple[int, list[str]]:
    plan = bindings_for(session_id, bindings)
    if not plan:
        return 0, []
    workflow = (workflow or ROOT / "workflow").resolve()
    failures: list[str] = []
    try:
        items = read_session_usage(session_id, projects_root)
    except (ValueError, OSError) as exc:
        return 0, [str(exc)]
    starts = [(_parse_ts(b["bound_at"]), b["case"]) for b in plan]
    per_case: dict[str, list[dict]] = {}
    for item in items:
        moment = _parse_ts(item["timestamp"])
        owner = None
        for start, case in starts:
            if start <= moment:
                owner = case
        if owner is not None:
            per_case.setdefault(owner, []).append(item)
    imported = 0
    for relative, case_items in per_case.items():
        try:
            task = (workflow / relative).resolve()
            if not task.is_relative_to(workflow):
                raise ValueError("case вне workflow")
            existing = {r["data"].get("request_id") for r in records(task) if r["kind"] == "usage"}
            added = 0
            for item in case_items:
                data = usage_event(item, session_id)
                if data["request_id"] in existing:
                    continue
                append(task, "usage", data, actor="claude-stop-import", run_id=f"claude:{session_id}")
                existing.add(data["request_id"])
                added += 1
            if added:
                sync(task)
            imported += added
        except (ValueError, OSError, KeyError, TypeError) as exc:
            failures.append(f"{relative}: {exc}")
    return imported, failures
