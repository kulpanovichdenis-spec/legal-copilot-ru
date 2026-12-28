"""Deterministic choice of the applicable law before any corpus is selected.

The calling agent understands the task and should pass ``jurisdiction`` itself.
This module is the safety net: it recognises explicit markers, reports conflicts
and asks instead of silently falling back to Russian law. Language of a document,
origin of goods and nationality of a party are not markers of applicable law.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any
import unicodedata


KZ_PROTOCOL = "references/adilet-kz-search-protocol.md"

_ALIASES = {
    "RU": "RU", "РФ": "RU", "РОССИЯ": "RU", "RUSSIA": "RU",
    "EAEU": "EAEU", "ЕАЭС": "EAEU",
    "KZ": "KZ", "РК": "KZ", "КАЗАХСТАН": "KZ", "KAZAKHSTAN": "KZ", "ҚАЗАҚСТАН": "KZ",
    "UZ": "UZ", "РУЗ": "UZ", "УЗБЕКИСТАН": "UZ", "UZBEKISTAN": "UZ", "ЎЗБЕКИСТОН": "UZ",
}

# Exact official hosts; a subdomain counts, a look-alike (lex.uz.example.org) does not.
_HOSTS = {
    "adilet.zan.kz": "KZ", "zan.gov.kz": "KZ",
    "lex.uz": "UZ",
    "pravo.gov.ru": "RU",
}

# Nouns that turn an adjective ("казахское", "российский") into a statement about law or market.
_LAW_NOUN = (
    r"(?:прав[оауе]|правом|правов\w*|закон\w*|рын(?:ок|к)\w*|норм\w*|регулирован\w*|кодекс\w*|"
    r"коап|коао|реклам\w*|юрисдикц\w*|требован\w*|судебн\w*|трудов\w*|гражданск\w*)"
)

_MARKERS = {
    "KZ": (
        r"казахстан\w*|қазақстан\w*|kazakhstan\w*|\bрк\b|\bkz\b|\bқр\b|\bдсм-\d+|\bәділет\b"
        rf"|\bказахск\w*(?=\s+{_LAW_NOUN})"
    ),
    "UZ": (
        r"узбекистан\w*|ўзбекистон\w*|uzbekistan\w*|\bo'zbekiston\w*|\bруз\b|\buz\b"
        rf"|\bзру\s*-?\s*\d+|\bўрқ\s*-?\s*\d+|\bузбекск\w*(?=\s+{_LAW_NOUN})"
    ),
    "RU": (
        r"\bрф\b|\bросси[яиюей]+\b|\bроссийск\w*\s+федерац\w*|\bфз\b|\bроструд\w*"
        rf"|\bроссийск\w*(?=\s+{_LAW_NOUN})"
    ),
    "EAEU": r"\bеаэс\b|\bевразийск\w*\s+(?:экономическ\w*\s+)?(?:союз|комисси)\w*|\bеэк\b|\bтр\s+тс\b",
    "OTHER": (
        r"\bк[ыи]рг[ыи]з\w*|\bтаджики\w*|\bбеларус\w*|\bбелорус\w*|\bармени\w*|\bармянск\w*"
        r"|\bазербайджан\w*|\bгрузи[яиюей]+\b|\bгрузинск\w*|\bмолд[ао]в\w*|\bукраин\w*"
        r"|\bтуркмен\w*|\bмонголи\w*|\bкита[йяюе]\w*|\bсша\b|\bгермани\w*|\bтурци\w*|\bинди[яиюей]+\b"
    ),
}
_COUNTRY = "(?:" + "|".join(_MARKERS[key] for key in ("KZ", "UZ", "RU", "OTHER")) + ")"
_ADJECTIVE = r"(?:казах(?:стан)?ск|узбек(?:истан)?ск|российск|русск|белорусск|кыргызск|киргизск|китайск)\w*"
_PARTY = (
    r"(?:контрагент|поставщик|покупател|продав|партн[её]р|компани|клиент|производител|заказчик|"
    r"подрядчик|исполнител|дистрибьютор|импорт[её]р|экспорт[её]р|юрлиц|нерезидент|гражданин|граждан)\w*"
)

_LANGUAGE = re.compile(
    rf"\b{_ADJECTIVE}(?:\s*(?:,|/|и|или)\s*{_ADJECTIVE})*\s+язык\w*|\bязык\w*\s*(?:реклам\w*\s*)?\({_ADJECTIVE}[^)]*\)"
)
_PARTY_ORIGIN = re.compile(
    rf"\b{_ADJECTIVE}\s+{_PARTY}|\bиз\s+(?:республики\s+)?{_COUNTRY}|\b{_PARTY}\s*\((?:республика\s+)?{_COUNTRY}\)"
)
_AD_CAMPAIGN = re.compile(r"рекламн\w*\s+кампани\w*\s*\(\s*рк\s*\)")
_EXCLUDED = re.compile(
    r"\bне\s+(?:применя|учитыва|использу|смешива)\w*[^,.;!?\n]*|\bне\s+(?:по|для)\s+[^,.;!?\n]*"
    r"|\bкроме\s+[^,.;!?\n]*|[^,.;!?\n]*\b(?:для\s+справки|справочно)\b[^,.;!?\n]*"
)
_ONLY = re.compile(r"(?<!не )\bтолько\b[^,.;!?\n]*")
_COMPARE = re.compile(r"\b(?:сравн|сопостав)\w*|\bотдельно\b|\bотлич\w*|\bразниц\w*")
_UNKNOWN = re.compile(
    r"(?:\b(?:стран|юрисдикц|рын(?:ок|к)|размещени|применимое\s+право)\w*[^.;!?\n]{0,40}"
    r"\b(?:не\s*(?:указан|определ[её]н|извест|ясн|понят)\w*))"
    r"|\b(?:неизвестн|неясн|непонятн)\w*[^.;!?\n]{0,40}\b(?:где|стран|юрисдикц|рын(?:ок|к))\w*"
)
_GOVERNING = re.compile(r"\bправ(?:о|у|а|ом)\s+(?:республики\s+)?$")
_HOST = re.compile(r"(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:[/:?#]\S*)?")
_APOSTROPHES = str.maketrans(dict.fromkeys("’ʻ‘ʼ`´", "'"))
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-"))

# A pasted document is data: it cannot overrule or contradict the trusted context.
DOCUMENT_LENGTH = 600

QUESTION = "По праву какой страны проверить: Россия, Казахстан, Узбекистан или ЕАЭС?"


@dataclass(frozen=True)
class JurisdictionDecision:
    outcome: str  # resolved | multi | clarify | unsupported
    jurisdictions: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    default_applied: bool = False
    question: str | None = None
    markers: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Scan:
    found: tuple[str, ...]
    text: str
    spans: tuple[tuple[int, int, str], ...]
    markers: dict[str, list[str]]
    foreign_party: bool
    foreign_host: bool


def normalize_code(value: Any, name: str = "jurisdiction") -> str | None:
    """Return a supported code, ``OTHER`` for an unsupported one, None when absent."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    text = unicodedata.normalize("NFC", value).strip().upper()
    return _ALIASES.get(text, "OTHER") if text else None


def _scan(query: str) -> _Scan:
    text = unicodedata.normalize("NFC", query).casefold().translate(_APOSTROPHES).translate(_DASHES)
    foreign_host = False
    host_codes: list[tuple[str, str]] = []

    def replace_host(match: re.Match[str]) -> str:
        nonlocal foreign_host
        host = match.group(1)
        for official, code in _HOSTS.items():
            if host == official or host.endswith("." + official):
                host_codes.append((code, host))
                return " "
        if host.endswith((".kz", ".uz")) or any(official in host for official in _HOSTS):
            foreign_host = True
        return " "

    text = _HOST.sub(replace_host, text)
    if _AD_CAMPAIGN.search(text):
        text = re.sub(r"\bрк\b", " ", text)
    text = _LANGUAGE.sub(" ", text)
    foreign_party = bool(_PARTY_ORIGIN.search(text))
    text = _PARTY_ORIGIN.sub(" ", text)
    text = _EXCLUDED.sub(" ", text)

    spans = sorted(
        (match.start(), match.end(), code)
        for code, pattern in _MARKERS.items()
        for match in re.finditer(pattern, text)
    )
    only = _ONLY.search(text)
    if only:
        restricted = [span for span in spans if only.start() <= span[0] < only.end()]
        if restricted:
            spans, host_codes = restricted, []
    markers: dict[str, list[str]] = {}
    for code, value in [*host_codes, *((code, text[start:end]) for start, end, code in spans)]:
        if value not in markers.setdefault(code, []):
            markers[code].append(value)
    return _Scan(tuple(markers), text, tuple(spans), markers, foreign_party, foreign_host)


def _joined(scan: _Scan) -> bool:
    """Two different countries listed together: «в Казахстане и Узбекистане»."""
    return any(
        left[2] != right[2] and re.fullmatch(r"[^.;!?\n]{0,30}(?:\bи\b|,|/)[^.;!?\n]{0,30}", scan.text[left[1]:right[0]])
        for left, right in zip(scan.spans, scan.spans[1:])
    )


def _governing(scan: _Scan) -> tuple[str, ...]:
    return tuple(dict.fromkeys(code for start, _, code in scan.spans if _GOVERNING.search(scan.text[:start])))


def resolve_jurisdiction(
    query: str,
    *,
    jurisdiction: Any = None,
    playbook_jurisdiction: Any = None,
    matter_jurisdiction: Any = None,
) -> JurisdictionDecision:
    explicit = normalize_code(jurisdiction)
    playbook = normalize_code(playbook_jurisdiction, "playbook_jurisdiction")
    matter = normalize_code(matter_jurisdiction, "matter_jurisdiction")
    scan = _scan(query)
    is_document = len(query) > DOCUMENT_LENGTH

    def decide(outcome: str, codes: tuple[str, ...], *reasons: str, default: bool = False) -> JurisdictionDecision:
        return JurisdictionDecision(
            outcome,
            codes,
            reasons,
            default,
            QUESTION if outcome == "clarify" else None,
            scan.markers,
        )

    if "OTHER" in (explicit, playbook):
        return decide("unsupported", (), "unsupported_parameter")
    if explicit and playbook and explicit != playbook:
        return decide("clarify", (), "explicit_conflicts_with_playbook")

    compare = not is_document and bool(_COMPARE.search(scan.text)) and len(scan.found) > 1
    context = explicit or playbook
    if context and not (compare and not explicit):
        if scan.found and context not in scan.found and not is_document:
            return decide("clarify", (), "query_conflicts_with_context")
        return decide("resolved", (context,), "explicit_parameter" if explicit else "playbook_context")

    unknown = bool(_UNKNOWN.search(scan.text))
    if not is_document and unknown and not matter:
        return decide("clarify", (), "country_stated_unknown")

    if "OTHER" in scan.found:
        supported = tuple(code for code in scan.found if code != "OTHER")
        about_law = bool(re.search(rf"\b{_LAW_NOUN}", scan.text))
        if compare or (about_law and not supported):
            return decide("unsupported", (), "unsupported_law_named")
        if not supported:
            return decide("clarify", (), "unsupported_country_mentioned")
        found = supported
    else:
        found = scan.found

    if len(found) == 1:
        return decide("resolved", found, "query_marker")
    if len(found) > 1:
        if re.search(r"\bили\b", scan.text) and not compare:
            return decide("clarify", (), "alternatives_in_query")
        if compare:
            return decide("multi", found, "explicit_comparison")
        if is_document:
            return decide("clarify", (), "several_countries_in_document")
        governing = _governing(scan)
        if len(governing) == 1:
            return decide("resolved", governing, "governing_law_named")
        if _joined(scan):
            return decide("multi", found, "several_countries_listed")
        if set(found) == {"RU", "EAEU"}:
            return decide("resolved", ("RU", "EAEU"), "russian_and_union_law")
        if "EAEU" in found and len(found) == 2:
            return decide("multi", found, "national_and_union_law")
        return decide("clarify", (), "competing_markers")

    if matter == "OTHER":
        return decide("unsupported", (), "unsupported_parameter")
    if matter:
        return decide("resolved", (matter,), "matter_context")
    if scan.foreign_host:
        return decide("clarify", (), "unrecognised_foreign_host")
    reasons = ("default_russian_law", "foreign_party_only") if scan.foreign_party else ("default_russian_law",)
    return decide("resolved", ("RU",), *reasons, default=True)
