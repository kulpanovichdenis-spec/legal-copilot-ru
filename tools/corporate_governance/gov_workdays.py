# -*- coding: utf-8 -*-
"""Рабочие дни по производственному календарю РФ (references/production-calendar-ru.yaml).

Года нет в календаре — None, а не догадка: перенос выходных на новый год утверждает Правительство РФ.
"""
from __future__ import annotations

import datetime as dt
import functools
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_store as store  # noqa: E402

CALENDAR = store.ROOT / "references" / "production-calendar-ru.yaml"
DAY = dt.timedelta(days=1)


@functools.lru_cache(maxsize=None)
def _data(path: Path = CALENDAR) -> dict:
    if not path.is_file():
        raise store.GovError(f"нет производственного календаря: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=None)
def days_off(year: int) -> frozenset[dt.date] | None:
    """Нерабочие дни года при пятидневной неделе; None — года в календаре нет."""
    entry = _data()["years"].get(year)
    if entry is None:
        return None
    holidays = _data()["holidays"]
    new_year, other = ([dt.date.fromisoformat(f"{year}-{md}") for md in holidays[key]] for key in ("new_year", "other"))
    first, last = dt.date(year, 1, 1), dt.date(year, 12, 31)
    off = {day for i in range((last - first).days + 1) if (day := first + i * DAY).weekday() >= 5}
    for move in entry["transfers"]:
        off.discard(dt.date.fromisoformat(move["from"]))
        off.add(dt.date.fromisoformat(move["to"]))
    weekend_holidays = [day for day in sorted(other) if day.weekday() >= 5]
    off.update(new_year, other)
    for day in weekend_holidays:
        while day in off:
            day += DAY
        off.add(day)
    return frozenset(off)


def is_working(day: dt.date) -> bool | None:
    off = days_off(day.year)
    return None if off is None else day not in off


def add_working_days(start: dt.date, count: int) -> dt.date | None:
    """count-й рабочий день после start (день события не считается); None — не хватает года в календаре."""
    day = start
    while count > 0:
        day += DAY
        working = is_working(day)
        if working is None:
            return None
        count -= working
    return day


def act(year: int) -> str:
    return _data()["years"][year]["act"]
