#!/usr/bin/env python3
"""State Duty Calculator (гosposhlina) — deterministic core of court-jurisdiction-resolver.

Two-module split from the ТЗ (§55-58): this file is the CALCULATOR
(arithmetic + versioned rules); the PAYMENT RESOLVER (banking requisites)
is deliberately NOT here — those are online-only operational data, never
computed and never taken from model memory (see references/court-online-resolver.md).

Safety contract:
- Formulas run in Python, never "estimated" by an LLM (ТЗ §116).
- Every rule carries effective_from/effective_to and a confidence tag:
    verified_fulltext — checked verbatim against the official text (НК РФ,
                         pravo.gov.ru nd=102067058, 2026-09-16) during build.
    search_synthesis  — aggregated from search-engine summaries, NOT
                         verbatim-checked; never returned as PAYABLE, only
                         as a MANUAL_REVIEW_REQUIRED estimate.
- Missing claim_amount for an assessable claim -> CANNOT_CALCULATE, never
  a guessed value (ТЗ §71).
- Unrecognised exemption code -> flagged UNKNOWN_CODE, never silently
  treated as "no exemption applies" nor as "exemption applies" (ТЗ §77
  spirit: refuse rather than guess in either direction).

2026-09-16: rebuilt after direct verification against pravo.gov.ru
(протокол references/pravo-gov-ru-search-protocol.md). Earlier
search_synthesis numbers for non-property/act-challenge categories and
for АПК exemptions turned out to be wrong or fabricated on spot-check —
see git history / tools/court_jurisdiction/rules/*.yaml comments for the
specific corrections. All `fixed_rates` and `exemptions` entries below are
now verified_fulltext.

Usage:
    python -m tools.court_jurisdiction.state_duty calculate
        --regime GPK|APK
        --claim-type property_assessable|fixed|writ_of_payment|bankruptcy_incidental|
                     arbitral_award_enforcement|arbitral_award_annulment|other
        [--fixed-category CODE] [--claimant-type individual|organization]
        [--amount N] [--exemption CODE ...]
        [--calculation-date YYYY-MM-DD] [--claims-file claims.json]
    python -m tools.court_jurisdiction.state_duty list-rules --regime GPK|APK
    python -m tools.court_jurisdiction.state_duty selftest
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import yaml

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

RULES_DIR = Path(__file__).parent / "rules"
REGIMES = ("GPK", "APK")
# Доля от шкалы пп. 1 п. 1: 30 % — лист по решению третейского суда, 100 % — отмена такого решения.
SHARE_TYPES = ("arbitral_award_enforcement", "arbitral_award_annulment")
CLAIM_TYPES = ("property_assessable", "fixed", "writ_of_payment", "bankruptcy_incidental", *SHARE_TYPES, "other")
APPEAL_CATEGORIES = ("appeal", "cassation", "cassation_supreme")


class StateDutyError(Exception):
    pass


# ---------- rules loading ----------

def _load_yaml(name: str) -> dict:
    path = RULES_DIR / name
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise StateDutyError(f"файл правил повреждён: {path}")
    return data


def load_rates() -> dict:
    return _load_yaml("state_duty_rates.yaml")


def load_exemptions() -> dict:
    return _load_yaml("state_duty_exemptions.yaml")


def _select_versioned(rules: list, calc_date: dt.date):
    """Pick the rule whose [effective_from, effective_to) window covers calc_date.
    Never falls back to "closest" — no match means CANNOT_CALCULATE, not a guess."""
    for rule in rules:
        start = dt.date.fromisoformat(rule["effective_from"])
        end_s = rule.get("effective_to")
        end = dt.date.fromisoformat(end_s) if end_s else None
        if start <= calc_date and (end is None or calc_date < end):
            return rule
    return None


# ---------- bracket arithmetic (ТЗ §62-63) ----------

def calc_bracket(amount: float, brackets: list[dict]) -> tuple[float, dict]:
    """amount -> (duty, matched_bracket). Deterministic, no rounding surprises:
    duty = base + percent% * (amount - excess_over), capped at max_total if set."""
    if amount < 0:
        raise StateDutyError("цена иска не может быть отрицательной")
    for b in brackets:
        upper = b.get("upper")
        if upper is None or amount <= upper:
            duty = b["base"] + (b.get("percent", 0) / 100.0) * max(0, amount - b.get("excess_over", 0))
            if b.get("max_total") is not None:
                duty = min(duty, b["max_total"])
            return round(duty, 2), b
    raise StateDutyError("сумма превышает все известные пороги правила — проверить таблицу")


def _property_rule(regime: str, calc_date: dt.date):
    rules = load_rates().get("property_assessable", {}).get(regime, [])
    return _select_versioned(rules, calc_date)


# ---------- exemption check (ТЗ §67-70, EXEMPTION CHECK) ----------

def check_exemptions(regime: str, exemption_codes: list[str], amount: float | None,
                     claim_type: str = "property_assessable", fixed_category: str | None = None) -> dict:
    """Always runs (ТЗ §67: 'до выдачи суммы обязательно выполнить EXEMPTION CHECK'),
    even with an empty exemption_codes list — the result records what was checked
    and found, so 'no exemption' is a documented outcome, not a silent skip."""
    exemptions = load_exemptions().get("exemptions", {}).get(regime, [])
    by_code = {e["code"]: e for e in exemptions}
    result = {"performed": True, "checked_codes": list(by_code.keys()), "matches": []}
    for code in exemption_codes or []:
        rule = by_code.get(code)
        if rule is None:
            result["matches"].append({
                "code": code, "status": "UNKNOWN_CODE",
                "note": f"льгота '{code}' не закодирована в state_duty_exemptions.yaml — "
                        f"сверить ст. 333.35-333.37 НК РФ напрямую, не пропускать молча.",
            })
            continue
        entry = {"code": code, "rule_id": rule["rule_id"], "source": rule["source"],
                  "confidence": rule["confidence"], "type": rule["type"]}
        if rule["type"] == "full":
            entry["status"] = "EXEMPT"
            entry["amount_after_exemption"] = 0
        elif rule["type"] == "threshold":
            threshold = rule["threshold_amount"]
            if claim_type == "fixed" or (claim_type == "bankruptcy_incidental" and fixed_category):
                # Порог из п. 3 ст. 333.36 / 333.37 касается только имущественных и смешанных исков;
                # требование без цены иска освобождено по п. 2 полностью.
                if rule.get("property_only"):
                    entry["status"] = "CANNOT_APPLY"
                    entry["note"] = "льгота дана только по искам имущественного характера — применимость решает юрист"
                else:
                    entry["status"] = "EXEMPT"
                    entry["amount_after_exemption"] = 0
                    if fixed_category in APPEAL_CATEGORIES:
                        entry["note"] = ("освобождение жалоб — по п. 2; для потребителей так же считает Минфин "
                                         "(письмо от 14.03.2025 № 03-05-06-03/25128, не норма права)")
            elif amount is None:
                entry["status"] = "CANNOT_APPLY"
                entry["note"] = "нужна цена иска, чтобы применить порог льготы"
            elif amount <= threshold:
                entry["status"] = "EXEMPT"
                entry["amount_after_exemption"] = 0
            else:
                entry["status"] = "PARTIAL"
                entry["threshold_amount"] = threshold
        elif rule["type"] == "share":
            if claim_type == "property_assessable":
                entry["status"] = "PARTIAL_SHARE"
                entry["exempt_percent"] = rule["exempt_percent"]
            else:
                entry["status"] = "CANNOT_APPLY"
                entry["note"] = "льгота дана по искам имущественного характера — применимость решает юрист"
        result["matches"].append(entry)
    return result


# ---------- top-level calculate ----------

def _calculate(
    regime: str,
    claim_type: str,
    claimant_type: str | None = None,
    amount: float | None = None,
    exemption_codes: list[str] | None = None,
    calculation_date: dt.date | None = None,
    fixed_category: str | None = None,
) -> dict:
    if regime not in REGIMES:
        raise StateDutyError(f"regime должен быть один из {REGIMES}, получено {regime!r}")
    if claim_type not in CLAIM_TYPES:
        raise StateDutyError(f"claim_type должен быть один из {CLAIM_TYPES}, получено {claim_type!r}")
    calc_date = calculation_date or dt.date.today()

    exemption_result = check_exemptions(regime, exemption_codes or [], amount, claim_type, fixed_category)
    full_exempt = next((m for m in exemption_result["matches"] if m.get("status") == "EXEMPT"), None)

    out = {
        "regime": regime,
        "claim_type": claim_type,
        "claimant_type": claimant_type,
        "claim_amount": amount,
        "calculation_date": calc_date.isoformat(),
        "exemption_check": exemption_result,
        "calculated_at": dt.datetime.now().isoformat(timespec="seconds"),
    }

    if full_exempt:
        out.update(status="EXEMPT", amount=0,
                    legal_basis=full_exempt["source"], rule_id=full_exempt["rule_id"])
        return out

    partial = next((m for m in exemption_result["matches"] if m.get("status") == "PARTIAL"), None)
    share = next((m for m in exemption_result["matches"] if m.get("status") == "PARTIAL_SHARE"), None)

    if partial and claim_type != "property_assessable":
        out.update(status="MANUAL_REVIEW_REQUIRED",
                   note="цена требования выше порога льготы, а п. 3 ст. 333.36 / 333.37 НК РФ говорит только об "
                        "исковых заявлениях — размер пошлины для этого заявления определяет юрист")
        return out
    if partial and share:
        out.update(status="MANUAL_REVIEW_REQUIRED",
                   note="одновременно заявлены льгота с порогом и льгота в части пошлины — порядок их сочетания "
                        "НК РФ не определяет, решает юрист")
        return out
    not_applied = [m["note"] for m in exemption_result["matches"]
                   if m.get("status") == "CANNOT_APPLY" and claim_type != "property_assessable"]
    if not_applied:
        out["warning"] = "; ".join(not_applied)

    if claim_type == "property_assessable":
        if amount is None:
            out.update(status="CANNOT_CALCULATE", missing=["claim_amount"])
            return out
        rule = _property_rule(regime, calc_date)
        if rule is None:
            out.update(status="CANNOT_CALCULATE",
                        missing=[f"нет версии правила property_assessable/{regime} на дату {calc_date}"])
            return out

        duty, bracket = calc_bracket(amount, rule["brackets"])
        if partial:
            # п. 3 ст. 333.36 / п. 3 ст. 333.37 НК РФ: пошлина с полной цены иска минус
            # пошлина с суммы порога — не пошлина с превышения (шкала прогрессивная).
            threshold_duty, _ = calc_bracket(partial["threshold_amount"], rule["brackets"])
            out["full_duty"], out["threshold_duty"] = duty, threshold_duty
            duty = round(duty - threshold_duty, 2)
        if share:
            out["full_duty"] = duty
            duty = round(duty * (100 - share["exempt_percent"]) / 100.0, 2)

        out.update(
            status="PARTIALLY_EXEMPT" if partial or share else "PAYABLE",
            amount=duty,
            legal_basis=rule["source"],
            rule_id=rule["rule_id"],
            bracket_used=bracket,
        )
        if rule["confidence"] != "verified_fulltext":
            out["warning"] = "правило не сверено дословно — confidence=" + rule["confidence"]
        return out

    if claim_type == "writ_of_payment":
        if amount is None:
            out.update(status="CANNOT_CALCULATE", missing=["claim_amount"],
                        note="судебный приказ считается от суммы имущественного требования")
            return out
        prop_rule = _property_rule(regime, calc_date)
        writ_rules = load_rates().get("writ_of_payment", {}).get(regime, [])
        writ_rule = _select_versioned(writ_rules, calc_date)
        if prop_rule is None or writ_rule is None:
            out.update(status="CANNOT_CALCULATE",
                        missing=[f"нет версии правила writ_of_payment/{regime} на дату {calc_date}"])
            return out
        prop_duty, _ = calc_bracket(amount, prop_rule["brackets"])
        duty = round(prop_duty * writ_rule["percent_of_property"] / 100.0, 2)
        floor = writ_rule.get("floor")
        floor_applied = False
        if floor is not None and duty < floor:
            duty = float(floor)
            floor_applied = True
        out.update(
            status="PAYABLE", amount=duty, legal_basis=writ_rule["source"],
            rule_id=writ_rule["rule_id"], property_duty_base=prop_duty, floor_applied=floor_applied,
        )
        return out

    if claim_type == "fixed":
        if fixed_category is None:
            out.update(status="CANNOT_CALCULATE", missing=["fixed_category"])
            return out
        fixed_rules = load_rates().get("fixed_rates", {}).get(regime, [])
        rule = _select_versioned(fixed_rules, calc_date)
        if rule is None:
            out.update(status="CANNOT_CALCULATE",
                        missing=[f"нет версии правила fixed_rates/{regime} на дату {calc_date}"])
            return out
        category = rule["categories"].get(fixed_category)
        if category is None:
            out.update(status="CANNOT_CALCULATE",
                        missing=[f"категория '{fixed_category}' не закодирована в fixed_rates/{regime} — "
                                 f"см. list-rules за перечнем известных категорий"])
            return out
        if claimant_type == "debtor_self" and "debtor_self_filing" in category:
            duty = category["debtor_self_filing"]
        elif "flat" in category:
            duty = category["flat"]
        else:
            if claimant_type not in ("individual", "organization"):
                out.update(status="CANNOT_CALCULATE", missing=["claimant_type"])
                return out
            duty = category[claimant_type]
        out.update(
            status="PAYABLE", amount=duty, legal_basis=category["basis"],
            rule_id=rule["rule_id"], fixed_category=fixed_category,
        )
        if rule["confidence"] != "verified_fulltext":
            out["warning"] = "правило не сверено дословно — confidence=" + rule["confidence"]
        return out

    if claim_type in SHARE_TYPES or claim_type == "bankruptcy_incidental":
        section = "bankruptcy_incidental_dispute" if claim_type == "bankruptcy_incidental" else claim_type
        rule = _select_versioned(load_rates().get(section, {}).get(regime, []), calc_date)
        if rule is None:
            out.update(status="CANNOT_CALCULATE",
                       missing=[f"нет версии правила {claim_type}/{regime} на дату {calc_date}"])
            return out
        if claim_type == "bankruptcy_incidental" and fixed_category:
            # База — пошлина за само требование по любому подходящему подпункту п. 1 ст. 333.21.
            if fixed_category not in rule["base_categories"]:
                out.update(status="CANNOT_CALCULATE",
                           missing=[f"категория '{fixed_category}' не используется как база обособленного спора; "
                                    f"допустимы: {', '.join(rule['base_categories'])}"])
                return out
            base = _calculate(regime, "fixed", claimant_type, calculation_date=calc_date,
                              fixed_category=fixed_category)
        else:
            base = _calculate(regime, "property_assessable", amount=amount, calculation_date=calc_date)
        if base["status"] != "PAYABLE":
            out.update(status=base["status"], missing=base.get("missing"))
            return out
        out.update(status="PAYABLE", amount=round(base["amount"] * rule["percent"] / 100.0, 2),
                   legal_basis=rule["source"], rule_id=rule["rule_id"],
                   duty_base=base["amount"], duty_base_basis=base["legal_basis"])
        return out

    # claim_type == "other": genuinely not covered by any coded table.
    out.update(
        status="MANUAL_REVIEW_REQUIRED",
        note="категория не входит в оцифрованные property_assessable/fixed/writ_of_payment — "
             "определить ставку напрямую по ст. 333.19-333.23 НК РФ (СОЮ/мировые) или "
             "ст. 333.21-333.22 НК РФ (арбитраж), либо запросить у юриста уточнение категории.",
    )
    return out


ROUNDING_BASIS = ("п. 6 ст. 52 НК РФ (ред. Федерального закона от 31.07.2023 № 389-ФЗ): сумма сбора исчисляется "
                  "в полных рублях; госпошлина — сбор (п. 1 ст. 333.16 НК РФ). Копейки округляются в большую "
                  "сторону (решение юриста 2026-10-16): переплата до рубля исключает недоплату и возврат заявления.")


def to_full_rubles(amount: float) -> int:
    """Сумма к уплате в полных рублях, любые копейки — в большую сторону (решение юриста 2026-10-16)."""
    from decimal import Decimal, ROUND_CEILING
    return int(Decimal(str(amount)).quantize(Decimal("1"), rounding=ROUND_CEILING))


def calculate(*args, **kwargs) -> dict:
    """Расчёт пошлины; `amount` — арифметика по ставке (с копейками), `payable_rub` — к уплате
    в полных рублях (это число ставится в документ и платёжку)."""
    out = _calculate(*args, **kwargs)
    if out.get("status") in ("PAYABLE", "PARTIALLY_EXEMPT") and out.get("amount") is not None:
        out["payable_rub"] = to_full_rubles(out["amount"])
        out["rounding_basis"] = ROUNDING_BASIS
    return out


def _property_part(claims: list[dict], regime: str, calculation_date: dt.date | None,
                   exemption_codes: list[str] | None) -> dict:
    """Пошлина по имущественным требованиям одного заявления."""
    if not claims:
        return {"status": "NOT_APPLICABLE", "amount": 0,
                "note": "имущественных требований нет — пошлина по пп. 1 п. 1 не начисляется"}

    def duty(amount: float, codes: list[str] | None = None) -> dict:
        return calculate(regime=regime, claim_type="property_assessable", amount=amount,
                         calculation_date=calculation_date, exemption_codes=codes)

    total = sum(c["amount"] for c in claims)
    summed = duty(total, exemption_codes)
    # Требования с одним `group` — части одного денежного требования (долг, проценты, неустойка).
    groups: dict[Any, float] = {}
    for i, c in enumerate(claims):
        key = c.get("group") or ("_single", i)
        groups[key] = groups.get(key, 0) + c["amount"]
    if regime != "GPK" or len(groups) == 1 or summed["status"] not in ("PAYABLE", "PARTIALLY_EXEMPT"):
        return summed

    # ГПК: п. 10 ч. 1 ст. 91 — цена иска «исходя из каждого требования в отдельности».
    # Решение юриста 2026-12-28: показывать обе суммы, выбирает юрист.
    separate = sum(duty(a)["amount"] for a in groups.values())
    for m in summed["exemption_check"]["matches"]:
        if m.get("status") == "PARTIAL":
            separate = max(0, separate - duty(m["threshold_amount"])["amount"])
        elif m.get("status") == "PARTIAL_SHARE":
            separate = separate * (100 - m["exempt_percent"]) / 100.0
    separate = round(separate, 2)
    if separate == summed["amount"]:
        return summed
    return {
        "status": "MANUAL_REVIEW_REQUIRED",
        "exemption_check": summed["exemption_check"],
        "options": [
            {"method": "each_claim_separately", "amount": separate, "payable_rub": to_full_rubles(separate),
             "basis": "п. 10 ч. 1 ст. 91 ГПК РФ — исходя из каждого требования в отдельности"},
            {"method": "sum_of_claims", "amount": summed["amount"], "payable_rub": summed["payable_rub"],
             "basis": "сложение требований; прямого правила в ГПК РФ нет"},
        ],
        "note": "самостоятельные имущественные требования в СОЮ: сумму выбирает юрист. Если это части одного "
                "денежного требования (долг, проценты, неустойка), задать им одинаковый `group`.",
    }


def calculate_multiple(claims: list[dict], regime: str, calculation_date: dt.date | None = None,
                        exemption_codes: list[str] | None = None) -> dict:
    """Несколько требований в одном заявлении.

    АПК: цена иска — сумма всех требований (пп. 3 п. 1 ст. 333.22 НК РФ). ГПК: см. _property_part.
    Неимущественные требования оплачиваются отдельно (пп. 1 п. 1 ст. 333.20 и пп. 1 п. 1 ст. 333.22 НК РФ).
    Льготы заявителя действуют на все требования; у отдельного неимущественного требования их можно
    заменить ключом `exemption_codes`."""
    property_claims = [c for c in claims if c.get("type") == "property_assessable"]
    other_claims = [c for c in claims if c.get("type") != "property_assessable"]
    return {
        "claims_count": len(claims),
        "property_claims_summed_to": sum(c["amount"] for c in property_claims),
        "combined_property_duty": _property_part(property_claims, regime, calculation_date, exemption_codes),
        "other_claims": [
            calculate(regime=regime, claim_type=c.get("type", "other"),
                      claimant_type=c.get("claimant_type"), amount=c.get("amount"),
                      fixed_category=c.get("fixed_category"), calculation_date=calculation_date,
                      exemption_codes=c.get("exemption_codes", exemption_codes))
            for c in other_claims
        ],
        "note": "АПК: имущественные требования складываются (пп. 3 п. 1 ст. 333.22 НК РФ). ГПК: складываются только "
                "части одного требования, для самостоятельных — выбор юриста (п. 10 ч. 1 ст. 91 ГПК РФ). "
                "Неимущественные требования оплачиваются сверх имущественных (пп. 1 п. 1 ст. 333.20 и "
                "пп. 1 п. 1 ст. 333.22 НК РФ).",
    }


# ---------- CLI ----------

def cmd_calculate(args) -> int:
    calc_date = dt.date.fromisoformat(args.calculation_date) if args.calculation_date else None
    if args.claims_file:
        claims = json.loads(Path(args.claims_file).read_text(encoding="utf-8"))
        result = calculate_multiple(claims, regime=args.regime, calculation_date=calc_date,
                                     exemption_codes=args.exemption)
    else:
        result = calculate(
            regime=args.regime, claim_type=args.claim_type, claimant_type=args.claimant_type,
            amount=args.amount, exemption_codes=args.exemption,
            calculation_date=calc_date, fixed_category=args.fixed_category,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_list_rules(args) -> int:
    rates = load_rates()
    exemptions = load_exemptions()
    out = {
        "property_assessable": rates.get("property_assessable", {}).get(args.regime, []),
        "fixed_rates": rates.get("fixed_rates", {}).get(args.regime, []),
        "writ_of_payment": rates.get("writ_of_payment", {}).get(args.regime, []),
        "exemptions": exemptions.get("exemptions", {}).get(args.regime, []),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="state_duty")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calculate")
    c.add_argument("--regime", required=True, choices=REGIMES)
    c.add_argument("--claim-type", choices=CLAIM_TYPES, default="property_assessable")
    c.add_argument("--fixed-category")
    c.add_argument("--claimant-type", choices=("individual", "organization", "debtor_self"))
    c.add_argument("--amount", type=float)
    c.add_argument("--exemption", action="append", default=[])
    c.add_argument("--calculation-date")
    c.add_argument("--claims-file")
    c.set_defaults(func=cmd_calculate)

    lr = sub.add_parser("list-rules")
    lr.add_argument("--regime", required=True, choices=REGIMES)
    lr.set_defaults(func=cmd_list_rules)

    st = sub.add_parser("selftest")
    st.set_defaults(func=lambda a: selftest())

    return p


def run(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


# ---------- selftest ----------

def selftest() -> int:
    ok = 0

    # 1. Property assessable, ГПК, mid-bracket — verified against ст. 333.19.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=700000)
    assert r["status"] == "PAYABLE", r
    assert r["amount"] == 15000 + 0.02 * 200000, r  # 19000
    ok += 1

    # 2. Property assessable, АПК, first bracket (flat 10000).
    r = calculate(regime="APK", claim_type="property_assessable", amount=50000)
    assert r["status"] == "PAYABLE" and r["amount"] == 10000, r
    ok += 1

    # 3. АПК top bracket respects max_total cap.
    r = calculate(regime="APK", claim_type="property_assessable", amount=2_000_000_000)
    assert r["amount"] == 10_000_000, r  # capped
    ok += 1

    # 4. Missing amount -> CANNOT_CALCULATE, never guessed.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=None)
    assert r["status"] == "CANNOT_CALCULATE" and r["missing"] == ["claim_amount"], r
    ok += 1

    # 5. Full exemption (labor) short-circuits to EXEMPT regardless of amount.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=5_000_000,
                  exemption_codes=["labor_claims"])
    assert r["status"] == "EXEMPT" and r["amount"] == 0, r
    ok += 1

    # 6. Threshold exemption (consumer, ст.333.36 п.2 пп.4+п.3): under threshold -> EXEMPT.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=500000,
                  exemption_codes=["consumer_claims"])
    assert r["status"] == "EXEMPT", r
    ok += 1

    # 7. Threshold exemption: over threshold -> duty(full) - duty(threshold), п. 3 ст. 333.36.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=1_100_000,
                  exemption_codes=["consumer_claims"])
    assert r["status"] == "PARTIALLY_EXEMPT", r
    assert r["amount"] == 1000, r  # 26 000 − 25 000
    ok += 1

    # 8. Unknown exemption code -> flagged, not silently ignored either way.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=100000,
                  exemption_codes=["not_a_real_code"])
    assert r["exemption_check"]["matches"][0]["status"] == "UNKNOWN_CODE", r
    assert r["status"] == "PAYABLE", r  # unknown code does not fabricate an exemption
    ok += 1

    # 9. Прогрессивная шкала: 3 млн и 10 млн с порогом 1 млн; скидки 50 % в НК РФ нет.
    for claim, expected in ((3_000_000, 20000), (10_000_000, 62000)):
        r = calculate(regime="GPK", claim_type="property_assessable", amount=claim,
                      exemption_codes=["consumer_claims"])
        assert r["amount"] == expected, r
    ok += 1

    # 10. Fixed non-property (verified_fulltext, 2026-09-16 correction) -> PAYABLE now,
    #     not MANUAL_REVIEW_REQUIRED — ГПК пп.3 п.1 ст.333.19: 3000 / 20000.
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="non_property",
                  claimant_type="organization")
    assert r["status"] == "PAYABLE" and r["amount"] == 20000, r
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="non_property",
                  claimant_type="individual")
    assert r["amount"] == 3000, r
    ok += 1

    # 11. Corrected value: act_challenge_nonnormative was wrongly 300/2000 before
    #     verification; the real ГПК figure (пп.7 п.1 ст.333.19) is 3000/15000.
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="act_challenge_nonnormative",
                  claimant_type="organization")
    assert r["amount"] == 15000, r
    ok += 1

    # 12. АПК exemption "labor_claims" was fabricated before verification — ст.333.37
    #     has no such category. It must now be UNKNOWN_CODE for APK.
    r = calculate(regime="APK", claim_type="property_assessable", amount=100000,
                  exemption_codes=["labor_claims"])
    assert r["exemption_check"]["matches"][0]["status"] == "UNKNOWN_CODE", r

    # 12a. Ст. 333.35 п. 1 пп. 11, 12: полное освобождение в СОЮ и арбитраже, без порога.
    for reg in REGIMES:
        for code in ("heroes_orden_slavy", "ww2_veterans"):
            r = calculate(regime=reg, claim_type="property_assessable", amount=5_000_000,
                          exemption_codes=[code])
            assert r["status"] == "EXEMPT" and r["amount"] == 0, r

    # 13. Real АПК exemption instead: bankruptcy debtor incidental disputes (full).
    r = calculate(regime="APK", claim_type="property_assessable", amount=100000,
                  exemption_codes=["bankrupt_debtor_incidental"])
    assert r["status"] == "EXEMPT", r
    ok += 1

    # 14. Flat fixed category (divorce, ГПК пп.5 п.1 ст.333.19 — flat 5000, no
    #     claimant_type distinction).
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="divorce")
    assert r["amount"] == 5000, r
    ok += 1

    # 15. Bankruptcy petition (АПК): debtor filing for own bankruptcy -> 0.
    r = calculate(regime="APK", claim_type="fixed", fixed_category="bankruptcy_petition",
                  claimant_type="debtor_self")
    assert r["amount"] == 0, r
    r = calculate(regime="APK", claim_type="fixed", fixed_category="bankruptcy_petition",
                  claimant_type="organization")
    assert r["amount"] == 100000, r
    ok += 1

    # 16. Writ of payment (АПК): 50% of property duty, floor 8000 руб.
    r = calculate(regime="APK", claim_type="writ_of_payment", amount=100000)
    prop = calculate(regime="APK", claim_type="property_assessable", amount=100000)
    assert r["property_duty_base"] == prop["amount"] == 10000, r
    assert r["amount"] == 8000 and r["floor_applied"] is True, r  # 50%*10000=5000 < floor 8000
    ok += 1

    # 17. Writ of payment (ГПК): 50% of property duty, no floor.
    full = calculate(regime="GPK", claim_type="property_assessable", amount=700000)
    r = calculate(regime="GPK", claim_type="writ_of_payment", amount=700000)
    assert r["amount"] == round(full["amount"] * 0.5, 2), r
    ok += 1

    # 18. Unknown fixed category -> CANNOT_CALCULATE, never a guessed number.
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="not_a_real_category")
    assert r["status"] == "CANNOT_CALCULATE", r
    ok += 1

    # 19. Rule versioning: a date before effective_from finds no rule.
    r = calculate(regime="APK", claim_type="property_assessable", amount=100000,
                  calculation_date=dt.date(2020, 1, 1))
    assert r["status"] == "CANNOT_CALCULATE", r
    ok += 1

    # 20. ГПК: части одного требования складываются; самостоятельные — обе суммы на выбор юриста.
    pair = [{"type": "property_assessable", "amount": 400000}, {"type": "property_assessable", "amount": 300000}]
    m = calculate_multiple([{**c, "group": "loan"} for c in pair], regime="GPK")
    assert m["property_claims_summed_to"] == 700000, m
    assert m["combined_property_duty"]["amount"] == full["amount"], m
    m = calculate_multiple(pair, regime="GPK")["combined_property_duty"]
    assert m["status"] == "MANUAL_REVIEW_REQUIRED" and "amount" not in m, m
    assert [o["amount"] for o in m["options"]] == [22500, 19000], m
    m = calculate_multiple(pair, regime="APK")["combined_property_duty"]
    assert m["status"] == "PAYABLE" and m["amount"] == 40000, m
    ok += 1

    # 21. Negative amount rejected outright.
    try:
        calc_bracket(-1, [{"upper": None, "base": 0, "percent": 0, "excess_over": 0}])
        raise AssertionError("отрицательная сумма должна падать")
    except StateDutyError:
        ok += 1

    # 22. Сумма к уплате — в полных рублях, копейки вверх (п. 6 ст. 52 НК РФ; решение юриста 2026-10-16).
    assert to_full_rubles(94472.77) == 94473 and to_full_rubles(32593.40) == 32594, "округление вверх"
    assert to_full_rubles(1000.01) == 1001 and to_full_rubles(1000.00) == 1000, "целые рубли не трогать"
    r = calculate(regime="APK", claim_type="property_assessable", amount=5464851.27)
    assert r["amount"] == 188945.54 and r["payable_rub"] == 188946 and "52" in r["rounding_basis"], r
    ok += 1

    # 23. Обособленный банкротный спор — 50 % от пошлины за само требование, а не от пп. 8.
    r = calculate(regime="APK", claim_type="bankruptcy_incidental", amount=10_000_000)
    assert r["amount"] == 162500 and r["duty_base"] == 325000, r
    r = calculate(regime="APK", claim_type="bankruptcy_incidental", fixed_category="non_property",
                  claimant_type="organization")
    assert r["amount"] == 25000, r
    r = calculate(regime="APK", claim_type="bankruptcy_incidental", fixed_category="bankruptcy_petition",
                  claimant_type="organization")
    assert r["status"] == "CANNOT_CALCULATE", r
    r = calculate(regime="APK", claim_type="bankruptcy_incidental", amount=10_000_000,
                  exemption_codes=["bankruptcy_creditors_confirmed"])
    assert r["status"] == "EXEMPT", r
    assert calculate(regime="GPK", claim_type="bankruptcy_incidental", amount=1)["status"] == "CANNOT_CALCULATE"
    ok += 1

    # 24. Льгота с порогом: чисто неимущественный иск освобождён (п. 2); приказ свыше порога — юристу.
    for regime, code in (("GPK", "consumer_claims"), ("APK", "disabled_claimant")):
        r = calculate(regime=regime, claim_type="fixed", fixed_category="non_property",
                      claimant_type="individual", exemption_codes=[code])
        assert r["status"] == "EXEMPT", r
    r = calculate(regime="GPK", claim_type="fixed", fixed_category="non_property", claimant_type="individual",
                  exemption_codes=["pensioners_pension_claims"])
    assert r["status"] == "PAYABLE" and "warning" in r, r
    r = calculate(regime="GPK", claim_type="writ_of_payment", amount=1_500_000, exemption_codes=["disabled_claimant"])
    assert r["status"] == "MANUAL_REVIEW_REQUIRED" and "amount" not in r, r
    ok += 1

    # 25. Смешанный иск: льгота действует и на неимущественное требование; без имущественных — нет их пошлины.
    moral = {"type": "fixed", "fixed_category": "non_property", "claimant_type": "individual"}
    for code, amount, expected in (("labor_claims", 5_000_000, 0), ("consumer_claims", 500_000, 0),
                                   ("consumer_claims", 3_000_000, 20000)):
        m = calculate_multiple([{"type": "property_assessable", "amount": amount}, moral], regime="GPK",
                               exemption_codes=[code])
        assert m["combined_property_duty"]["amount"] == expected and m["other_claims"][0]["amount"] == 0, m
    m = calculate_multiple([moral, moral], regime="APK")
    assert m["combined_property_duty"]["status"] == "NOT_APPLICABLE", m
    assert [o["amount"] for o in m["other_claims"]] == [15000, 15000], m
    ok += 1

    # 26. Шкала ГПК действует с той же даты, что остальные ставки 259-ФЗ; единственное жильё — платится 30 %.
    r = calculate(regime="GPK", claim_type="property_assessable", amount=700000,
                  calculation_date=dt.date(2024, 12, 1))
    assert r["amount"] == 19000, r
    r = calculate(regime="GPK", claim_type="property_assessable", amount=700000, exemption_codes=["only_housing_claims"])
    assert r["status"] == "PARTIALLY_EXEMPT" and r["amount"] == 5700, r
    ok += 1

    # 27. Решения третейских судов и новые фиксированные ставки.
    r = calculate(regime="APK", claim_type="arbitral_award_enforcement", amount=10_000_000)
    assert r["amount"] == 97500, r
    r = calculate(regime="GPK", claim_type="arbitral_award_annulment", amount=700000)
    assert r["amount"] == 19000, r
    for regime, cat, expected in (("APK", "injunction", 30000), ("GPK", "injunction", 10000),
                                  ("APK", "new_circumstances", 30000), ("GPK", "new_circumstances", 10000),
                                  ("APK", "duplicate_writ", 10000), ("GPK", "duplicate_writ", 1500),
                                  ("APK", "enforcement_motions", 10000), ("GPK", "enforcement_motions", 3000),
                                  ("GPK", "default_judgment_review", 1500), ("GPK", "alimony", 150)):
        assert calculate(regime=regime, claim_type="fixed", fixed_category=cat)["amount"] == expected, (regime, cat)
    ok += 1

    print(f"selftest OK ({ok} проверок)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except StateDutyError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        sys.exit(1)
