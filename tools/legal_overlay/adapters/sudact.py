"""Поиск и чтение судебных актов на sudact.ru по запросу юриста.

Схема обращения к сайту (опрос ``doc_ajax``, имена параметров, признаки сбоя),
справочник регионов ``data/sudact_dicts.json`` и часть правил разбора перенесены
на Python из проекта sudact-mcp-rs (https://github.com/strigov/sudact-mcp-rs),
который развивает sudact-mcp-server (https://github.com/mynka999/sudact-mcp-server).

Copyright (c) 2026 Aleksey Mynka
Copyright (c) 2026 strigov
Лицензия MIT, полный текст: licenses/sudact-mcp-rs-MIT.txt

Рамки использования (решение юриста 2026-12-30): один вопрос — один поиск,
без массового сбора и выгрузок, капча не обходится. sudact — вторичный
агрегатор: отмену и изменение актов он не показывает.
"""

from __future__ import annotations

import html
import json
import re
import ssl
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urljoin, urlsplit

import httpx
import truststore

from ..config import ConfigurationError, ProviderConnection
from ..models import ProviderDescriptor, ProviderHealth
from .base import ProviderAdapter


BASE_URL = "https://sudact.ru"
USER_AGENT = "interactive-legal-search/1.0"
DICTS_PATH = Path(__file__).resolve().parents[1] / "data" / "sudact_dicts.json"
STATE_PATH = Path(__file__).resolve().parents[3] / ".cache" / "sudact" / "state.json"

SECTIONS = ("arbitral", "regular", "magistrate", "vsrf")
TOOL_NAMES = ("sudact_search", "sudact_find_case", "sudact_get_decision")
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_PAGE = 50  # дальше листание сайта зацикливается
MAX_QUERY_WORDS = 5
MIN_INTERVAL_SECONDS = 1.0
SEARCH_DEADLINE_SECONDS = 30.0
DAILY_REQUEST_LIMIT = 500
BLOCK_PAUSE_SECONDS = 15 * 60
CACHE_SIZE = 40
MAX_TEXT_CHARS = 40_000
HEAD_CHARS = 1_800

NOTICE = (
    "secondary_public_aggregator: отмену и изменение акта sudact не показывает; "
    "пустая выдача не означает отсутствия практики"
)

FIELDS = {
    "query": "txt",
    "case_number": "case_doc",
    "article": "lawchunkinfo",
    "date_from": "date_from",
    "date_to": "date_to",
    "instance": "workflow_stage",
    "area": "area",
    "court": "court",
    "judge": "judge",
}
UNSUPPORTED = {
    "arbitral": {"instance"},
    "regular": set(),
    "magistrate": {"instance"},
    "vsrf": {"instance", "area", "court"},
}


class SudactError(RuntimeError):
    """Сбой источника или негодный фильтр. Никогда не выдаётся за пустой результат."""

    def __init__(self, reason: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.extra = extra


# --- Разбор -----------------------------------------------------------------


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _plain(fragment: str, *, blocks: bool = False) -> str:
    """HTML → текст. ``blocks=True`` сохраняет абзацы."""
    text = re.sub(r"(?s)<!--.*?-->", " ", fragment)
    text = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>", " ", text)
    if not blocks:
        return _collapse(html.unescape(re.sub(r"<[^>]*>", " ", text)))
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(?i)<(?:br|/?p|/?div|/?center|/?tr|/?li|/?h[1-6])\b[^>]*>", "\n", text)
    # Заглушки обезличивания («<адрес>», «<данные изъяты>») — текст, а не теги.
    text = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", text))
    lines = [_collapse(line) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


_LATIN = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


def normalize_case_number(value: Any) -> str:
    """«дело № A60 – 5533/2025» → «А60-5533/2025»."""
    text = re.sub(r"(?i)^\s*(?:по\s+)?(?:дел[оуа]\s*)?(?:№|N)?\s*", "", str(value or ""))
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", re.sub(r"\s+", "", text)).replace("\\", "/")
    text = text.upper().translate(_LATIN).strip(".,;:()")
    return re.sub(r"(/\d{4})Г$", r"\1", text)


def _case_key(value: str | None) -> str:
    """Ключ сравнения: «А40-1/25-87-828» и «А40-1/2025» — одно дело."""
    number = normalize_case_number(value)
    arbitral = re.match(r"(А\d+-\d+)/(\d{4}|\d{2})(?!\d)", number)
    if arbitral:
        year = arbitral.group(2)
        return f"{arbitral.group(1)}/{year if len(year) == 4 else '20' + year}"
    return number


def _card_case_number(title: str, snippet: str, section: str) -> str | None:
    match = re.search(r"по\s+делу\s*№\s*([^\s,;]+)", title)
    if match is None and section == "arbitral":
        match = re.search(r"\b([АA]\d{1,3}\s*-\s*\d+/\d{2,4})", snippet)
    if match is None:
        match = re.search(r"№\s*([^\s,;]+)", title)
    if match is None:
        return None
    # sudact дописывает прежние номера: «2-30/2025(2-369/2024;)~М-1885/2023».
    return normalize_case_number(re.split(r"[(~]", match.group(1))[0]) or None


def parse_total(text: str) -> tuple[int | None, bool]:
    """(число найденного, это нижняя граница)."""
    norm = _collapse(html.unescape(text)).casefold()
    match = re.search(r"найден[оа]?\s+((?:более|свыше)\s+)?(\d[\d ]*)\s*документ", norm)
    if match:
        return int(match.group(2).replace(" ", "")), bool(match.group(1))
    return (0, False) if "не найден" in norm else (None, False)


def _is_captcha(body: str) -> bool:
    if "check_captcha" in body or re.search(r"(?i)(?:id|name|class|src)=[\"'][^\"']*captcha", body):
        return True
    if "hr-h1" in body:
        return False
    low = body.casefold()
    return any(p in low for p in ("введите код с", "введите символы", "я не робот"))


def parse_cards(section: str, content: str) -> list[dict[str, Any]]:
    """Карточки выдачи. Карточка без ссылки на акт — признак смены вёрстки."""
    content = re.split(r"(?i)<[a-z]+\b[^>]*class=[\"'][^\"']*\bpage", content, maxsplit=1)[0]  # без листания
    listing = re.search(r"(?is)<ul\s+class=[\"']results[\"']\s*>(.*)", content)
    if listing is None:
        return []
    cards: list[dict[str, Any]] = []
    starts = [m.start() for m in re.finditer(r"(?i)<li\b[^>]*>\s*<div class=\"bookmarkBlock|<li>\s*<span class=\"numb", listing.group(1))]
    if not starts:
        starts = [m.start() for m in re.finditer(r"(?i)<li\b", listing.group(1))]
    chunks = [listing.group(1)[a:b] for a, b in zip(starts, [*starts[1:], None])]
    for chunk in chunks:
        link = re.search(r"(?is)<h4\b.*?<a\s[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", chunk)
        if link is None:
            if "снят с публикации" in _plain(chunk).casefold():
                continue
            raise SudactError("parser_mismatch", "карточка выдачи без ссылки на акт: вёрстка sudact изменилась")
        target = re.match(r"(?:https://sudact\.ru)?/([a-z]+)/doc/([A-Za-z0-9]{6,32})/", html.unescape(link.group(1)))
        if target is None or target.group(1) != section:
            raise SudactError("parser_mismatch", "ссылка карточки не ведёт на акт этого раздела")
        title = _plain(link.group(2))
        rest = chunk[link.end():]
        dispute_match = re.search(r"(?is)<div class=[\"']addution[\"']>(.*?)</div>", rest)
        dispute = _plain(dispute_match.group(1)) if dispute_match else ""
        if dispute_match:
            rest = rest[: dispute_match.start()] + rest[dispute_match.end():]
        justice = re.search(r"(?is)<div class=[\"']b-justice[\"']>(.*?)</div>", rest)
        court_line = _plain(justice.group(1)) if justice else ""
        court, _, category = court_line.rpartition(" - ")
        snippet = _plain(rest[justice.end():] if justice else rest).lstrip(". …")[:700]
        cards.append(
            {
                "doc_id": target.group(2),
                "section": section,
                "url": f"{BASE_URL}/{section}/doc/{target.group(2)}/",
                "sudact_title": title,
                "court": (court or court_line) or None,
                "category": (category if court else "") or None,
                "dispute": re.sub(r"^Суть спора:?\s*", "", dispute) or None,
                "case_number": _card_case_number(title, snippet, section),
                "snippet": snippet or None,
            }
        )
    return cards


def parse_search(section: str, page: int, body: str) -> dict[str, Any] | None:
    """Ответ ``doc_ajax``. ``None`` — поиск ещё идёт; сбой — :class:`SudactError`."""
    try:
        data = json.loads(body.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        # HTML вместо JSON — так сайт выводит на капчу.
        raise SudactError("upstream_blocked", "sudact ответил не выдачей (капча или ограничение доступа)") from exc
    if not isinstance(data, dict):
        raise SudactError("parser_mismatch", "неожиданный ответ поиска sudact")
    content = str(data.get("content") or "")
    statuses = [data[key] for key in ("status", "search_status") if data.get(key)]
    notices = " ".join(
        _plain(block)
        for block in re.findall(r"(?is)<div class=[\"']prompting[^\"']*[\"']>(.*?)</div>", content)
    )
    cards = parse_cards(section, content)
    if not cards and notices.startswith("Произошла ошибка"):
        raise SudactError("invalid_filter", notices)
    total, lower_bound = parse_total(str(data.get("total_found") or ""))
    if not cards:
        if not statuses:
            raise SudactError("parser_mismatch", "ответ sudact без статуса и без карточек")
        if any(status != "finished" for status in statuses):
            return None
        if "results2" in content:
            raise SudactError("upstream_unavailable", "вместо выдачи пришла лента свежих актов")
        if total is None:
            raise SudactError("parser_mismatch", "поиск завершён, но числа найденного нет")
        if total and page == 1 and "не найден" not in notices.casefold():
            raise SudactError("parser_mismatch", f"сайт сообщил о {total} актах, но карточек нет")
    relaxed = bool(cards) and (total == 0 or "не найден" in notices.casefold())
    return {"cards": cards, "total": total, "lower_bound": lower_bound, "relaxed": relaxed}


def parse_decision(section: str, doc_id: str, page: str) -> dict[str, Any]:
    canonical = re.search(r"(?i)<link[^>]*rel=[\"']canonical[\"'][^>]*>", page)
    if canonical and f"/{section}/doc/{doc_id}" not in canonical.group(0):
        raise SudactError("not_found", "по этой ссылке sudact открыл другую страницу")
    start = re.search(r"(?i)<hr\s+class=[\"']hr-h1[\"'][^>]*>", page)
    title = re.search(r"(?is)<h1\b[^>]*>(.*?)</h1>", page)
    if start is None or title is None:
        raise SudactError("parser_mismatch", "на странице нет текста акта: вёрстка sudact изменилась")
    tail = page[start.end():]
    stop = re.search(
        r"(?is)<h[1-6]\b[^>]*>\s*(?:Суд|Истцы|Ответчики|Судьи дела|Последние документы по делу)\s*:|"
        r"<div class=[\"'](?:h-col1-spacer|footer_adv)",
        tail,
    )
    text = _plain(tail[: stop.start()] if stop else tail, blocks=True)
    if not text:
        raise SudactError("parser_mismatch", "текст акта пуст")
    justice = re.search(r"(?is)<div class=[\"']b-justice[\"']>(.*?)</?div", page[: start.start()])
    judges = re.search(r"(?is)Судьи дела:\s*</h3>(.*?)<(?:div|h[1-6])\b", tail)
    return {
        "sudact_title": _plain(title.group(1)),
        "court": _plain(justice.group(1)) if justice else None,
        "judges": [
            name for name in (_collapse(n) for n in re.split(r"\(судья\)|\(подробнее\)", _plain(judges.group(1))))
            if name
        ] if judges else [],
        "text": text,
    }


_VERDICT = "(?:" + "|".join(r"\s?".join(w) for w in ("РЕШИЛ", "ПОСТАНОВИЛ", "ОПРЕДЕЛИЛ", "ПРИГОВОРИЛ")) + r")\s?[АИ]?\s*"
# Заглавными — отдельной строкой и без двоеточия («ОПРЕДЕЛИЛА»), строчными — только с ним.
_OPERATIVE = re.compile(rf"(?m)^[^\n]{{0,200}}?\b(?:{_VERDICT}:?|(?i:{_VERDICT}):)\s*$")


def operative_offset(text: str) -> int | None:
    """Начало резолютивной части — последнее «РЕШИЛ» отдельной строкой."""
    matches = list(_OPERATIVE.finditer(text))
    return matches[-1].start() if matches else None


# --- Адаптер ----------------------------------------------------------------


class SudactAdapter(ProviderAdapter):
    def __init__(
        self,
        connection: ProviderConnection,
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
        state_path: Path | None = STATE_PATH,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.connection = connection
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.state_path = state_path
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._dicts: dict[str, Any] | None = None

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            provider_id=self.connection.provider_id,
            adapter=self.connection.adapter,
            enabled=self.connection.enabled,
            configured=self.connection.configured,
            endpoint=self.connection.endpoint or BASE_URL,
            priority=self.connection.priority,
            capabilities=self.connection.capabilities,
            transitional_external_proxy=False,
            missing_secrets=self.connection.missing_secrets,
        )

    def owns_tool(self, name: str) -> bool:
        return name in TOOL_NAMES

    # --- Доступ к сайту: одна очередь, пауза, суточный предел ---

    def _load_state(self) -> dict[str, Any]:
        today = date.today().isoformat()
        state: Any = {}
        if self.state_path and self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        if not isinstance(state, dict):
            state = {}
        if state.get("day") != today:
            state = {"day": today, "requests": 0, "blocked_until": state.get("blocked_until", 0)}
        return state

    def _save_state(self, state: dict[str, Any]) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass

    def _block(self, detail: str) -> SudactError:
        state = self._load_state()
        state["blocked_until"] = time.time() + BLOCK_PAUSE_SECONDS
        self._save_state(state)
        return SudactError("upstream_blocked", f"{detail}; запросы остановлены на 15 минут")

    def _get(self, path: str, params: list[tuple[str, str]] | None = None, *, referer: str = "") -> str:
        """GET только внутри https://sudact.ru, с паузой и счётчиком запросов."""
        if str(self.connection.endpoint or BASE_URL).rstrip("/") != BASE_URL:
            raise ConfigurationError("sudact endpoint is outside the adapter allowlist")
        url = f"{BASE_URL}{path}" + (f"?{urlencode(params)}" if params else "")
        headers = {"User-Agent": USER_AGENT, "Accept-Language": "ru"}
        if referer:
            headers |= {"Referer": f"{BASE_URL}{referer}", "X-Requested-With": "XMLHttpRequest"}
        with httpx.Client(
            timeout=self.timeout_seconds,
            transport=self.transport,
            follow_redirects=False,
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        ) as client:
            retried = False
            for _ in range(MAX_REDIRECTS + 2):
                self._admit()
                try:
                    with client.stream("GET", url, headers=headers) as response:
                        content = bytearray()
                        for chunk in response.iter_bytes():
                            content += chunk
                            if len(content) > MAX_RESPONSE_BYTES:
                                raise SudactError("upstream_unavailable", "ответ sudact больше 8 МБ")
                except httpx.TimeoutException as exc:
                    raise SudactError("upstream_timeout", "sudact не ответил вовремя") from exc
                except httpx.HTTPError as exc:
                    if not retried:  # сайт изредка обрывает соединение: одна повторная попытка
                        retried = True
                        continue
                    raise SudactError("upstream_unavailable", f"sudact недоступен: {type(exc).__name__}") from exc
                if response.status_code in {301, 302, 303, 307, 308}:
                    url = urljoin(url, response.headers.get("location", ""))
                    parts = urlsplit(url)
                    if parts.scheme != "https" or parts.netloc not in {"sudact.ru", "www.sudact.ru"}:
                        raise SudactError("upstream_unavailable", "sudact перенаправил на посторонний адрес")
                    if "captcha" in parts.path:
                        raise self._block("sudact показал капчу")
                    continue
                if response.status_code in {403, 429}:
                    raise self._block(f"sudact ограничил доступ (HTTP {response.status_code})")
                if response.status_code in {404, 410}:
                    raise SudactError("not_found", "такой страницы на sudact нет")
                if response.status_code != 200:
                    raise SudactError("upstream_unavailable", f"sudact ответил HTTP {response.status_code}")
                return bytes(content).decode("utf-8", errors="replace")
        raise SudactError("upstream_unavailable", "слишком много перенаправлений")

    def _admit(self) -> None:
        state = self._load_state()
        wait = float(state.get("blocked_until") or 0) - time.time()
        if wait > 0:
            raise SudactError("upstream_blocked", f"пауза после блокировки, осталось {int(wait // 60) + 1} мин.")
        if int(state.get("requests") or 0) >= DAILY_REQUEST_LIMIT:
            raise SudactError("daily_limit", f"исчерпан суточный предел {DAILY_REQUEST_LIMIT} запросов к sudact")
        pause = MIN_INTERVAL_SECONDS - (time.monotonic() - self._last_request)
        if self._last_request and pause > 0:
            self._sleep(pause)
        self._last_request = time.monotonic()
        state["requests"] = int(state.get("requests") or 0) + 1
        self._save_state(state)

    # --- Фильтры ---

    def _lookup(self, section: str, kind: str, value: str) -> str:
        """Название региона, округа или инстанции → код раздела."""
        if self._dicts is None:
            self._dicts = json.loads(DICTS_PATH.read_text(encoding="utf-8"))["sections"]
        items = self._dicts[section].get(kind, [])
        wanted = _collapse(value).casefold()
        exact = [i for i in items if i["name"].casefold() in {wanted, f"город {wanted}"}]
        found = exact or [i for i in items if wanted in i["name"].casefold()]
        if len(found) != 1:
            raise SudactError(
                "invalid_filter",
                f"{kind}: «{value}» не определяется однозначно",
                options=[i["name"] for i in (found or items)],
            )
        return str(found[0]["code"])

    def _autocomplete(self, section: str, kind: str, term: str) -> list[str]:
        body = self._get(f"/autocomplete/{section}/{kind}/", [("term", term)])
        try:
            values = json.loads(body.lstrip("\ufeff"))
        except json.JSONDecodeError as exc:
            raise self._block("sudact ответил не списком (капча или ограничение доступа)") from exc
        if not isinstance(values, list):
            raise SudactError("parser_mismatch", "неожиданный ответ автодополнения sudact")
        names = [str(v.get("label") or v.get("value") or "") if isinstance(v, dict) else str(v) for v in values]
        return list(dict.fromkeys(n.strip() for n in names if n.strip()))

    def _resolve_name(self, section: str, kind: str, label: str, terms: list[str]) -> str:
        """Сайт принимает суд, статью и судью только в своём написании."""
        for term in dict.fromkeys(terms):
            options = self._autocomplete(section, kind, term)
            if not options:
                continue
            exact = [o for o in options if o.casefold() == term.casefold()]
            if len(options) == 1 or len(exact) == 1:
                return (exact or options)[0]
            raise SudactError(
                "invalid_filter",
                f"{label}: подходит несколько вариантов, повторите с одним из них дословно",
                options=options[:15],
            )
        raise SudactError("invalid_filter", f"{label}: sudact не знает значения «{terms[0]}»")

    def _build_params(self, section: str, args: dict[str, Any]) -> tuple[list[tuple[str, str]], dict[str, str]]:
        given = {key: _collapse(str(args.get(key) or "")) for key in FIELDS}
        given = {key: value for key, value in given.items() if value}
        if not given:
            raise SudactError("invalid_filter", "нужен текст запроса или хотя бы один фильтр")
        too_long = [key for key, value in given.items() if len(value) > 300]
        if too_long:
            raise SudactError("invalid_filter", f"слишком длинное значение: {', '.join(too_long)}")
        bad = sorted(UNSUPPORTED[section] & set(given))
        if bad:
            raise SudactError("invalid_filter", f"раздел {section} не поддерживает фильтр: {', '.join(bad)}")
        words = [w for w in re.findall(r"[\w-]+", given.get("query", "")) if len(w) > 2]
        if len(words) > MAX_QUERY_WORDS:
            raise SudactError(
                "invalid_filter",
                "поиск sudact буквальный, все слова должны быть в акте: оставьте 2–4 характерных слова, "
                "статью передайте отдельно в article",
            )
        for key in ("date_from", "date_to"):
            if key in given:
                given[key] = _site_date(given[key])
        if "case_number" in given:
            given["case_number"] = normalize_case_number(given["case_number"])
        applied = dict(given)
        for key, kind in (("area", "area"), ("instance", "instance")):
            if key in given:
                given[key] = self._lookup(section, kind, given[key])
        if "court" in given:
            name = given["court"]
            short = re.sub(r"(?i)^арбитражный суд\s+", "АС ", name)
            given["court"] = applied["court"] = self._resolve_name(section, "court", "court", [name, short])
        if "article" in given:
            term = re.sub(r"(?i)^(?:статья|ст\.?)\s*", "", given["article"])
            short = re.sub(r"(?i)\s+(?:РФ|Российской Федерации)$", "", term)
            given["article"] = applied["article"] = self._resolve_name(
                section, "lawchunkinfo", "article", [given["article"], short]
                if given["article"].startswith("Статья ") else [short, term]
            )
        if "judge" in given:
            given["judge"] = applied["judge"] = self._resolve_name(section, "judge", "judge", [given["judge"]])
        params = []
        for key, field in FIELDS.items():
            if key in given:
                if key == "area" and section == "arbitral":
                    field = "region"
                params.append((f"{section}-{field}", given[key]))
        return params, applied

    # --- Инструменты ---

    def _run_search(self, section: str, params: list[tuple[str, str]], page: int) -> dict[str, Any]:
        """Как скрипт сайта: первый запрос запускает поиск, следующие забирают выдачу."""
        query = params + ([("page", str(page))] if page > 1 else [])
        referer = f"/{section}/doc/?{urlencode(query)}"
        waited, pause = 0.0, 2.4
        while True:
            stamp = ("_", str(int(time.time() * 1000)))
            body = self._get(f"/{section}/doc_ajax/", [*query, stamp], referer=referer)
            try:
                result = parse_search(section, page, body)
            except SudactError as exc:
                if exc.reason == "upstream_blocked":
                    raise self._block(exc.detail) from exc
                raise
            if result is not None:
                return result
            if waited >= SEARCH_DEADLINE_SECONDS:
                raise SudactError("upstream_timeout", "поиск sudact не успел завершиться; это не пустой результат")
            self._sleep(pause)
            waited += pause
            pause = 0.8 if waited <= 2.4 else min(pause * 1.5, 5.0)

    def search(self, args: dict[str, Any]) -> dict[str, Any]:
        section = _section(args.get("section"))
        page = _integer(args.get("page", 1), "page", 1, MAX_PAGE)
        params, applied = self._build_params(section, args)
        found = self._run_search(section, params, page)
        result: dict[str, Any] = {
            "status": "OK",
            "section": section,
            "filters": applied,
            "page": page,
            "total_found": found["total"],
            "total_is_lower_bound": found["lower_bound"],
            "results": found["cards"],
            "next_page": page + 1
            if page < MAX_PAGE and (found["lower_bound"] or (found["total"] or 0) > page * 10)
            else None,
            "warnings": [NOTICE, "sudact_title и snippet — навигация: реквизиты и позицию брать из открытого текста акта"],
        }
        if found["relaxed"]:
            result |= {
                "status": "NO_EXACT_MATCH",
                "total_found": 0,
                "total_is_lower_bound": False,
                "results": [],
                "next_page": None,
                "relaxed_examples": found["cards"][:3],
            }
            result["warnings"].append("по точному запросу актов нет; relaxed_examples сайт подобрал по ослабленному запросу")
        elif not found["cards"]:
            result["status"] = "EMPTY_PAGE" if found["total"] else "NOT_FOUND"
        return result

    def find_case(self, args: dict[str, Any]) -> dict[str, Any]:
        number = normalize_case_number(args.get("case_number"))
        if not re.search(r"\d", number):
            raise SudactError("invalid_filter", "case_number: нужен номер дела")
        if args.get("section"):
            sections = [_section(args["section"])]
        else:
            sections = ["arbitral", "vsrf"] if re.match(r"А\d", number) else ["regular", "magistrate"]
        matched: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        opened = 0
        for section in sections:
            call = {"case_number": number}
            if args.get("court") and "court" not in UNSUPPORTED[section]:
                call["court"] = args["court"]
            try:
                params, _ = self._build_params(section, call)
                found = self._run_search(section, params, 1)
            except SudactError as exc:
                failures.append({"section": section, "reason": exc.reason, "detail": exc.detail, **exc.extra})
                continue
            for card in found["cards"]:
                if found["relaxed"]:
                    other.append(card)
                    continue
                if card["case_number"] is None and opened < 4:
                    # В заголовке номера нет — сверить по шапке самого акта.
                    opened += 1
                    try:
                        head = self._decision(section, card["doc_id"])["text"][:HEAD_CHARS]
                    except SudactError as exc:
                        failures.append({"section": section, "url": card["url"], "reason": exc.reason, "detail": exc.detail})
                        head = ""
                    numbers = re.findall(r"[АA]\d{1,3}\s*-\s*\d+\s*/\s*\d{2,4}", head)
                    card["case_number"] = normalize_case_number(numbers[0]) if numbers else None
                (matched if _case_key(card["case_number"]) == _case_key(number) else other).append(card)
        if not matched and failures:
            return {"status": "FAILED", "case_number": number, "failures": failures,
                    "similar_numbers": other[:5], "warnings": ["сбой источника, а не отсутствие актов"]}
        warnings = [NOTICE, "sudact публикует не все инстанции: полноту и судьбу дела сверять по карточке дела"]
        if not re.match(r"А\d", number):
            warnings.append("номер дела общей юрисдикции уникален только внутри суда: сверить суд")
        return {
            "status": "OK" if matched else "NOT_FOUND",
            "case_number": number,
            "sections": sections,
            "results": matched,
            "similar_numbers": other[:5],
            "failures": failures,
            "warnings": warnings,
        }

    def _decision(self, section: str, doc_id: str) -> dict[str, Any]:
        """Разобранный акт; повторное чтение берётся из памяти, на диск акты не пишутся."""
        key = (section, doc_id)
        decision = self._cache.get(key)
        if decision is None:
            page = self._get(f"/{section}/doc/{doc_id}/")
            if _is_captcha(page):
                raise self._block("sudact показал капчу")
            decision = parse_decision(section, doc_id, page)
            decision["retrieved_at"] = datetime.now(timezone.utc).isoformat()
            self._cache[key] = decision
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return decision

    def get_decision(self, args: dict[str, Any]) -> dict[str, Any]:
        reference = str(args.get("url") or "").strip()
        match = re.match(r"(?:https?://(?:www\.)?sudact\.ru)?/?([a-z]+)/doc/([A-Za-z0-9]{6,32})(?:[/?#]|$)", reference)
        if match is None:
            raise SudactError("invalid_filter", "url: нужна ссылка вида https://sudact.ru/arbitral/doc/<id>/")
        section, doc_id = _section(match.group(1)), match.group(2)
        view = str(args.get("view") or "operative")
        if view not in {"operative", "full"}:
            raise SudactError("invalid_filter", "view: operative или full")
        decision = self._decision(section, doc_id)
        text = decision["text"]
        result: dict[str, Any] = {
            "status": "OK",
            "url": f"{BASE_URL}/{section}/doc/{doc_id}/",
            **{k: decision[k] for k in ("sudact_title", "court", "judges", "retrieved_at")},
            "total_chars": len(text),
            "warnings": [NOTICE, "суд, номер дела и дату брать из текста акта, а не из sudact_title"],
        }
        needle = _collapse(str(args.get("find") or ""))
        if needle:
            spots = [m.start() for m in re.finditer(re.escape(needle), text, re.IGNORECASE)]
            result["match_count"] = len(spots)
            result["fragments"] = [
                {"offset": p, "text": text[max(0, p - 400): p + len(needle) + 600]} for p in spots[:8]
            ]
            return result
        if view == "operative":
            start = operative_offset(text)
            result["head"] = text[:HEAD_CHARS]
            result["operative"] = text[start: start + 8_000] if start is not None else None
            if start is None:
                result["warnings"].append("резолютивная часть не распознана: открыть view=full")
            result["warnings"].append("мотивировка не показана: для вывода о позиции суда открыть view=full")
            return result
        offset = _integer(args.get("offset", 0), "offset", 0, 10_000_000)
        limit = _integer(args.get("limit", 20_000), "limit", 1, MAX_TEXT_CHARS)
        end = min(offset + limit, len(text))
        result |= {"offset": offset, "text": text[offset:end], "next_offset": end if end < len(text) else None}
        return result

    def health(self) -> ProviderHealth:
        if not self.connection.enabled:
            return ProviderHealth(self.connection.provider_id, "disabled")
        try:
            with self._lock:
                options = self._autocomplete("arbitral", "court", "9 ААС")
        except Exception as exc:
            return ProviderHealth(self.connection.provider_id, "not_responding", detail=str(exc))
        return ProviderHealth(
            self.connection.provider_id,
            "connected",
            data={"probe": "court_autocomplete", "options": len(options), "requests_today": self._load_state()["requests"]},
        )

    def list_tools(self) -> list[dict[str, Any]]:
        section = {
            "type": "string",
            "enum": list(SECTIONS),
            "description": "arbitral — арбитражные суды; regular — суды общей юрисдикции; magistrate — мировые; vsrf — ВС РФ",
        }
        text = {"type": "string"}
        return [
            {
                "name": "sudact_search",
                "description": (
                    "Search published Russian court acts on sudact.ru, mainly first instance, appeal and courts of "
                    "general jurisdiction. Use after the local base and ConsultantPlus. Matching is literal: pass 2-4 "
                    "distinctive words and put the statute article into `article`. One question, one search; no bulk "
                    "collection. Never send party names or matter details."
                ),
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "section": section,
                        "query": {"type": "string", "description": "2–4 характерных слова"},
                        "article": {"type": "string", "description": "например «333 ГК»"},
                        "date_from": {"type": "string", "description": "YYYY-MM-DD"},
                        "date_to": {"type": "string", "description": "YYYY-MM-DD"},
                        "area": {"type": "string", "description": "регион; для arbitral — судебный округ («Московский»)"},
                        "court": {"type": "string", "description": "например «АС города Москвы», «9 ААС»"},
                        "judge": text,
                        "instance": {"type": "string", "description": "только regular: Первая инстанция, Апелляция, Кассация"},
                        "page": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 1},
                    },
                    "required": ["section"],
                },
            },
            {
                "name": "sudact_find_case",
                "description": "Find acts published on sudact.ru for one exact Russian case number; other numbers are listed separately.",
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"case_number": text, "section": section, "court": text},
                    "required": ["case_number"],
                },
            },
            {
                "name": "sudact_get_decision",
                "description": (
                    "Open one court act from sudact.ru: head and operative part by default, view=full for the whole "
                    "text in windows, find=<text> for passages. Read the reasoning before stating the court's position."
                ),
                "inputSchema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "url": text,
                        "view": {"type": "string", "enum": ["operative", "full"], "default": "operative"},
                        "find": text,
                        "offset": {"type": "integer", "minimum": 0, "default": 0},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_TEXT_CHARS, "default": 20000},
                    },
                    "required": ["url"],
                },
            },
        ]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        handlers = {
            "sudact_search": self.search,
            "sudact_find_case": self.find_case,
            "sudact_get_decision": self.get_decision,
        }
        if name not in handlers:
            raise KeyError(f"unknown sudact tool: {name}")
        with self._lock:
            try:
                return handlers[name](arguments)
            except SudactError as exc:
                return {
                    "status": "FAILED",
                    "reason": exc.reason,
                    "detail": exc.detail,
                    **exc.extra,
                    "warnings": ["это сбой или негодный фильтр, а не отсутствие практики"],
                }


def _section(value: Any) -> str:
    section = str(value or "").strip()
    if section not in SECTIONS:
        raise SudactError("invalid_filter", f"section: одно из {', '.join(SECTIONS)}")
    return section


def _integer(value: Any, name: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise SudactError("invalid_filter", f"{name}: нужно целое число") from exc
    if not low <= number <= high:
        raise SudactError("invalid_filter", f"{name}: от {low} до {high}")
    return number


def _site_date(value: str) -> str:
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, pattern).strftime("%d.%m.%Y")
        except ValueError:
            continue
    raise SudactError("invalid_filter", f"дата «{value}»: нужен вид ГГГГ-ММ-ДД")
