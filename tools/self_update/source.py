"""Что это за папка: общая диагностика для обновления (update.py) и перехода (migrate.py).

Только чтение и только стандартная библиотека. Папка распознаётся по данным Git
(корень, источник, ветка), а не по имени и не по наличию каталога .git:
в worktree .git — файл, а папка внутри чужого репозитория — не его рабочая копия.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Публичная сборка подставляет сюда адрес публичного репозитория (manifest.yaml, replacements).
SOURCE_URL = "https://github.com/kulpanovichdenis-spec/legal-copilot-ru.git"
# Прежний источник первых копий. История не связана с публичной: обновить нельзя, только перейти.
PREVIOUS_SLUG = "github.com/kulpanovichdenis-spec/legal-copilot"
BRANCH = "main"

MISSING = "missing"
EMPTY = "empty"
MANAGED = "managed"
PREVIOUS_SOURCE = "previous_source"
OTHER_SOURCE = "other_source"
OTHER_BRANCH = "other_branch"
BROKEN_GIT = "broken_git"
NO_HISTORY = "no_history"
UNKNOWN = "unknown"


class GitError(RuntimeError):
    """Команда Git не выполнилась; текст уже без учётных данных."""


def scrub(text: str) -> str:
    """Убрать логин и токен из адресов: https://user:token@host → https://host."""
    return re.sub(r"(\w+://)[^/@\s]+@", r"\1", text)


def run_git(args: list[str], cwd: Path, *, stdin: bytes | None = None, check: bool = True) -> bytes:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, input=stdin or b"", env=env)
    except FileNotFoundError as exc:
        raise GitError("Git не найден. Порядок действий — SETUP.md, шаг 0.") from exc
    if check and r.returncode != 0:
        raise GitError(scrub(r.stderr.decode("utf-8", "replace")).strip() or f"git {args[0]}: код {r.returncode}")
    return r.stdout


def git_text(args: list[str], cwd: Path) -> str:
    return run_git(args, cwd).decode("utf-8", "replace").strip()


def git_paths(args: list[str], cwd: Path) -> list[str]:
    """Список путей из команды с -z: без кавычек и кодов вместо кириллицы."""
    return [p for p in run_git(args, cwd).decode("utf-8", "surrogateescape").split("\0") if p]


def slug(url: str) -> str:
    """Сравнимый вид адреса: github.com/владелец/проект, без логина, .git и регистра."""
    s = url.strip()
    m = re.match(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(?!\\)([^\\]+)$", s)
    if m and len(m.group(1)) > 1:  # ssh-вид «хост:владелец/проект»; C:\... — не адрес
        s = f"{m.group(1)}/{m.group(2)}"
    s = re.sub(r"^\w+://", "", s)
    s = re.sub(r"^[^/@]+@", "", s)
    return re.sub(r"\.git$", "", s.rstrip("/"), flags=re.I).lower()


def same_path(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


_LINK_TAGS = {0xA000000C, 0xA0000003}  # символьная ссылка и junction; файлы облачных дисков — не ссылки


def is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_TAGS


def looks_like_copilot(folder: Path) -> bool:
    return (
        (folder / "skills" / "contract-review" / "SKILL.md").is_file()
        and (folder / "references").is_dir()
        and ((folder / "AGENTS.md").is_file() or (folder / "CLAUDE.md").is_file())
    )


@dataclass(frozen=True)
class Place:
    state: str
    message: str


def identify(folder: Path) -> Place:
    folder = Path(folder)
    if not folder.exists():
        return Place(MISSING, "папки нет, возможна новая установка")
    if not folder.is_dir():
        return Place(UNKNOWN, "это файл, а не папка")
    if not any(folder.iterdir()):
        return Place(EMPTY, "папка пуста, возможна новая установка")

    try:
        top = git_text(["rev-parse", "--show-toplevel"], folder)
    except GitError as exc:
        if (folder / ".git").exists():
            return Place(BROKEN_GIT, f"история версий есть, но Git не может её прочитать: {exc}")
        if "not a git repository" not in str(exc):
            raise
        top = ""
    if not top or not same_path(Path(top), folder):
        if (folder / ".git").exists():
            return Place(BROKEN_GIT, "в папке есть .git, но Git не считает её рабочей копией")
        where = f" (папка лежит внутри другого проекта: {top})" if top else ""
        if looks_like_copilot(folder):
            return Place(NO_HISTORY, "это копия Legal Copilot без истории версий" + where)
        return Place(UNKNOWN, "папка не похожа на Legal Copilot" + where)

    try:
        origin = slug(git_text(["config", "--get", "remote.origin.url"], folder))
    except GitError:
        origin = ""
    if origin != slug(SOURCE_URL):
        if origin == PREVIOUS_SLUG and looks_like_copilot(folder):
            return Place(PREVIOUS_SOURCE, "копия получена из прежнего источника, истории версий не связаны")
        return Place(OTHER_SOURCE, f"источник: {origin or 'не задан'}, ожидался {slug(SOURCE_URL)}")
    branch = git_text(["branch", "--show-current"], folder)
    if branch != BRANCH:
        return Place(OTHER_BRANCH, f"открыта ветка «{branch or 'без ветки'}», обновляется только «{BRANCH}»")
    return Place(MANAGED, "рабочая копия с нужным источником и веткой")


def state_file(repo: Path, name: str) -> Path:
    """Локальный журнал внутри служебной папки Git: не попадает ни в проект, ни в профиль."""
    p = Path(git_text(["rev-parse", "--git-path", f"legal-copilot/{name}"], repo))
    return p if p.is_absolute() else Path(repo) / p
