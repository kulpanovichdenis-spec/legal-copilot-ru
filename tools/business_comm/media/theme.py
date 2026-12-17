#!/usr/bin/env python3
"""Тема оформления медиапакета (brand_theme.v1).

Порядок поиска: явный --theme → profile/knowledge/brand/theme.yaml → default_theme.yaml.
Значения конкретного бренда живут только в профиле пользователя, не в коде.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:  # media.py запускается и как скрипт
    sys.path.append(str(ROOT))

from tools.profile.profile_lib import ProfileRootError, profile_subpath  # noqa: E402

DEFAULT_THEME = HERE / "default_theme.yaml"
COLOR_KEYS = ("primary", "ink", "muted", "bg", "surface", "accent")
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


class ThemeError(ValueError):
    pass


def profile_theme() -> Path:
    try:
        return profile_subpath("knowledge", "brand", "theme.yaml")
    except ProfileRootError as exc:
        raise ThemeError(str(exc)) from exc


def locate(explicit: str | Path | None = None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise ThemeError(f"тема не найдена: {p}")
        return p
    own = profile_theme()
    return own if own.exists() else DEFAULT_THEME


def validate(data: dict, where: str = "theme") -> list[str]:
    errs = []
    if data.get("schema") != "brand_theme.v1":
        errs.append(f"{where}: schema должен быть brand_theme.v1")
    colors = data.get("colors") or {}
    for k in COLOR_KEYS:
        v = colors.get(k)
        if not (isinstance(v, str) and HEX.match(v)):
            errs.append(f"{where}: colors.{k} — нужен цвет вида #RRGGBB")
    grad = data.get("gradient") or []
    if len(grad) < 2 or not all(isinstance(c, str) and HEX.match(c) for c in grad):
        errs.append(f"{where}: gradient — минимум два цвета #RRGGBB")
    if not data.get("font_stack"):
        errs.append(f"{where}: font_stack обязателен")
    return errs


def load(explicit: str | Path | None = None) -> dict:
    path = locate(explicit)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    errs = validate(data, path.name)
    if errs:
        raise ThemeError("; ".join(errs))
    data["_path"] = str(path)
    data["_is_default"] = path.resolve() == DEFAULT_THEME.resolve()
    logo = data.get("logo")
    data["_logo_path"] = str((path.parent / logo).resolve()) if logo else None
    data.setdefault("email", {}).setdefault("width", 600)
    data["email"].setdefault("button_radius", 6)
    return data


def gradient_css(theme: dict) -> str:
    stops = theme["gradient"]
    n = len(stops) - 1
    return "linear-gradient(90deg," + ",".join(f"{c} {round(100 * i / n)}%" for i, c in enumerate(stops)) + ")"


def gradient_steps(theme: dict, count: int = 30) -> list[str]:
    """Дискретные цвета градиента — для почтовых клиентов без CSS-градиентов."""
    stops = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in theme["gradient"]]
    out = []
    for k in range(count):
        t = k / (count - 1) * (len(stops) - 1)
        i = min(int(t), len(stops) - 2)
        f = t - i
        rgb = [round(a + (b - a) * f) for a, b in zip(stops[i], stops[i + 1])]
        out.append("#%02X%02X%02X" % tuple(rgb))
    return out


def css_vars(theme: dict) -> str:
    c = theme["colors"]
    return (":root{" + "".join(f"--{k}:{c[k]};" for k in COLOR_KEYS)
            + f"--grad:{gradient_css(theme)};--font:{theme['font_stack']};"
            + "--ease:cubic-bezier(.34,1.4,.5,1);}")
