#!/usr/bin/env python3
"""Однократный переход со старой папки Legal Copilot на обновляемую копию.

Запускается из новой рабочей копии. Старая папка только читается.

    plan   --old <папка>    показать, что переносится и что требует решения юриста
    copy   --old <папка>    перенести данные (решения: --take / --leave / --leave-rest)
    verify --old <папка>    сверить перенос; только после него можно открывать новую папку

Повторный запуск продолжает начатый перенос. Содержимое документов не выводится:
в отчёте количество и размер, поимённо — только файлы, по которым нужно решение.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == "__main__" and __package__ in (None, ""):
    _root = Path(__file__).resolve().parents[2]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from tools.profile.profile_lib import ProfileRootError, parse_pointer, repo_root, resolve_profile_root
from tools.self_update import source
from tools.self_update.source import GitError, git_paths, git_text, is_link, run_git
from tools.watch.core import daemon_running

OK, INCOMPLETE, WRONG_PLACE, DECIDE, STOP = 0, 4, 6, 7, 8

USER_DIRS = ("profile/", "workflow/")
SKIP_DIRS = {"__pycache__", "node_modules", ".pytest_cache"}
SKIP_ROOT = {".git", ".cache", ".agents/skills", ".claude/skills", ".claude/worktrees"}
# Создаются заново на новом месте.
REGENERATED = {"profile/INDEX.md", "workflow/_watcher/daemon.lock", ".profile-path"}
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
JUNK_SUFFIXES = (".pyc", ".pyo", ".tmp", ".temp", ".lnk", ".lc-part")
SPACE_RESERVE = 200 * 1024 * 1024
# Больше этой доли отличий — версия старой копии не установлена.
UNKNOWN_VERSION_SHARE = 0.1


def long(path: Path) -> str:
    """Путь длиннее 260 знаков Windows открывает только с префиксом."""
    p = os.path.abspath(path)
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(long(path), "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def blob_shas(path: Path) -> set[str]:
    """Идентификаторы содержимого как в Git: как есть и с переводами строк LF."""
    with open(long(path), "rb") as f:
        data = f.read()
    return {hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest() for d in (data, data.replace(b"\r\n", b"\n"))}


# ---------- опись старой папки ----------

@dataclass
class Inventory:
    data: dict[str, int] = field(default_factory=dict)       # переносится: путь → размер
    edited: list[str] = field(default_factory=list)          # базовые файлы с отличиями
    unknown: list[str] = field(default_factory=list)         # назначение неизвестно
    links: list[str] = field(default_factory=list)           # ссылки: содержимое не копируется
    snapshots: set[str] = field(default_factory=set)         # открытые базы SQLite
    errors: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)         # временные файлы и ярлыки
    own_history: list[str] = field(default_factory=list)     # свои ветки и отложенные правки Git
    external_profile: Path | None = None
    version: str = ""                                        # опознанная версия или пусто

    @property
    def to_decide(self) -> list[str]:
        return sorted(self.edited + self.unknown + self.links)


def walk(old: Path, inv: Inventory) -> dict[str, int]:
    """Все файлы старой папки; по ссылкам и junction не ходим."""
    files: dict[str, int] = {}
    stack = [""]
    while stack:
        rel_dir = stack.pop()
        try:
            entries = list(os.scandir(long(old / rel_dir)))
        except OSError:
            inv.errors.append(rel_dir or ".")
            continue
        for e in entries:
            rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
            if rel in SKIP_ROOT or rel in REGENERATED:
                continue
            if is_link(Path(e.path)):
                inv.links.append(rel)
            elif e.is_dir():
                if e.name not in SKIP_DIRS:
                    stack.append(rel)
            else:
                files[rel] = e.stat().st_size
    return files


def history(new: Path) -> tuple[dict[str, set[str]], list[tuple[str, dict[str, str]]]]:
    """Все содержимые каждого пути за историю и изменения по версиям, от старых к новым."""
    raw = run_git(["log", "--first-parent", "--diff-merges=first-parent", "--root", "--reverse", "--raw",
                   "--no-abbrev", "--no-renames", "-z", "--format=%x01%H", "HEAD"], new)
    seen: dict[str, set[str]] = {}
    steps: list[tuple[str, dict[str, str]]] = []
    for block in raw.decode("utf-8", "surrogateescape").split("\x01")[1:]:
        fields = [f.lstrip("\n") for f in block.split("\0")]
        commit, changes = fields[0].strip(), {}
        rest = [f for f in fields[1:] if f]
        for meta, path in zip(rest[::2], rest[1::2]):
            blob = meta.split()[3]
            changes[path] = blob
            if set(blob) != {"0"}:
                seen.setdefault(path, set()).add(blob)
        steps.append((commit, changes))
    return seen, steps


def recognise(own: dict[str, set[str]], steps) -> tuple[str, float]:
    """Версия с наименьшим числом отличий и доля отличающихся файлов."""
    tree: dict[str, str] = {}
    differs: set[str] = set()
    best = ("", 1.0)
    for commit, changes in steps:
        for path, blob in changes.items():
            if set(blob) == {"0"}:
                tree.pop(path, None)
                differs.discard(path)
                continue
            tree[path] = blob
            (differs.discard if blob in own.get(path, ()) else differs.add)(path)
        share = len(differs) / len(tree) if tree else 1.0
        if share <= best[1]:
            best = (commit, share)
    return best


def old_git_edits(old: Path) -> tuple[set[str], set[str]] | None:
    """Для копии с историей: базовые файлы и правки (незакоммиченные и свои коммиты)."""
    if source.identify(old).state in {source.NO_HISTORY, source.UNKNOWN, source.BROKEN_GIT}:
        return None
    tracked = set(git_paths(["ls-tree", "-r", "--name-only", "-z", "HEAD"], old))
    edits = set(git_paths(["diff", "--name-only", "--no-renames", "-z", "HEAD"], old))
    upstream = f"refs/remotes/origin/{source.BRANCH}"
    base = run_git(["merge-base", "HEAD", upstream], old, check=False).decode().strip()
    if base:
        edits |= set(git_paths(["diff", "--name-only", "--no-renames", "-z", base, "HEAD"], old))
    return tracked, edits


def ignored_by_git(new: Path, paths: list[str]) -> set[str]:
    if not paths:
        return set()
    payload = "\0".join(paths).encode("utf-8", "surrogateescape") + b"\0"
    out = run_git(["check-ignore", "--no-index", "-z", "--stdin"], new, stdin=payload, check=False)
    return {p for p in out.decode("utf-8", "surrogateescape").split("\0") if p}


def is_junk(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1].lower()
    return name in JUNK_NAMES or name.endswith(JUNK_SUFFIXES) or name.startswith("~$")


def is_live_sqlite(old: Path, rel: str, files: dict[str, int]) -> bool:
    if not (files.get(rel + "-wal") or files.get(rel + "-journal")):
        return False
    with open(long(old / rel), "rb") as f:
        return f.read(16) == b"SQLite format 3\0"


def take_inventory(old: Path, new: Path) -> Inventory:
    inv = Inventory()
    files = walk(old, inv)
    pointer = old / ".profile-path"
    inside = ""
    if pointer.is_file() and parse_pointer(pointer.read_text(encoding="utf-8-sig", errors="replace")):
        root = resolve_profile_root(old)  # ProfileRootError, если диск не подключён
        try:
            inside = root.relative_to(old.resolve()).as_posix() + "/"
        except ValueError:
            pass
        inv.external_profile = root
    user_dirs = USER_DIRS + ((inside,) if inside else ())

    trees = old / ".claude" / "worktrees"
    if trees.is_dir():
        inv.own_history = [f"рабочая копия .claude/worktrees/{p.name}" for p in sorted(trees.iterdir())]

    seen, steps = history(new)
    git_view = old_git_edits(old)
    base = {p for p in files if p in seen or (git_view and p in git_view[0])}
    own = {p: blob_shas(old / p) for p in base}
    if git_view is None:
        commit, share = recognise(own, steps)
        if share <= UNKNOWN_VERSION_SHARE:
            inv.version = git_text(["show", "-s", "--format=%h от %cs", commit], new)
    else:
        inv.version = git_text(["show", "-s", "--format=%h от %cs", "HEAD"], old)
        branches = git_text(["for-each-ref", "--format=%(refname:short)", "refs/heads"], old).splitlines()
        inv.own_history += [f"ветка {b}" for b in branches if b != source.BRANCH]
        inv.own_history += [f"отложенные правки {s}" for s in git_text(["stash", "list", "--format=%gd"], old).splitlines()]

    rest = []
    for rel in sorted(files):
        if rel in base:
            known = bool(own[rel] & seen.get(rel, set()))
            changed = rel in git_view[1] if git_view else True
            if changed and not known:
                inv.edited.append(rel)
        elif rel.startswith(user_dirs):
            inv.data[rel] = files[rel]
        elif is_junk(rel):
            inv.skipped.append(rel)
        else:
            rest.append(rel)
    ignored = ignored_by_git(new, rest)
    for rel in rest:
        if rel in ignored:
            inv.data[rel] = files[rel]
        else:
            inv.unknown.append(rel)

    for rel in list(inv.data):
        if is_live_sqlite(old, rel, files):
            inv.snapshots.add(rel)
            for suffix in ("-wal", "-shm", "-journal"):
                inv.data.pop(rel + suffix, None)
    for rel in inv.data:
        try:
            with open(long(old / rel), "rb"):
                pass
        except OSError:
            inv.errors.append(rel)
    return inv


# ---------- журнал ----------

def journal_path(new: Path) -> Path:
    return source.state_file(new, "migration.json")


def read_journal(new: Path) -> dict:
    try:
        return json.loads(journal_path(new).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_journal(new: Path, j: dict) -> None:
    j["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    p = journal_path(new)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def other_attempts(old: Path, new: Path) -> list[Path]:
    """Уже начатые переходы с этой же папки в соседних папках."""
    found = []
    for sibling in {*old.parent.iterdir(), *new.parent.iterdir()}:
        j = sibling / ".git" / "legal-copilot" / "migration.json"
        if not j.is_file() or source.same_path(sibling, new):
            continue
        try:
            if source.same_path(Path(json.loads(j.read_text(encoding="utf-8"))["old"]), old):
                found.append(sibling)
        except (OSError, ValueError, KeyError):
            continue
    return sorted(found)


# ---------- решения юриста ----------

def destination(rel: str) -> str:
    """Свой навык из базового каталога переезжает в профиль, остальное — на прежнее место."""
    return f"profile/{rel}" if rel.startswith("skills/") else rel


def covers(choice: str, rel: str) -> bool:
    choice = choice.replace("\\", "/").rstrip("/")
    return rel == choice or rel.startswith(choice + "/")


def apply_decisions(inv: Inventory, j: dict, take: list[str], leave: list[str], leave_rest: bool) -> list[str]:
    """Записать решения; вернуть ошибки."""
    errors = []
    decisions = j.setdefault("decisions", {})
    for choices, verdict in ((take, "take"), (leave, "leave")):
        for choice in choices:
            hit = [r for r in inv.to_decide if covers(choice, r)]
            if not hit:
                errors.append(f"{choice}: такого пункта нет в списке решений")
            for rel in hit:
                if verdict == "take" and rel not in inv.unknown:
                    errors.append(f"{rel}: базовый файл или ссылка целиком не переносятся; правку оформить в профиле")
                elif verdict == "take" and rel.startswith("skills/") and inv.external_profile:
                    errors.append(f"{rel}: профиль внешний, свой навык нужно положить туда отдельно")
                else:
                    decisions[rel] = verdict
    if leave_rest:
        for rel in inv.to_decide:
            decisions.setdefault(rel, "leave")
    return errors


def undecided(inv: Inventory, j: dict) -> list[str]:
    return [r for r in inv.to_decide if r not in j.get("decisions", {})]


def transfer_list(inv: Inventory, j: dict) -> dict[str, str]:
    """Что копировать: путь в старой папке → путь в новой."""
    out = {rel: rel for rel in inv.data}
    out.update({r: destination(r) for r in inv.unknown if j.get("decisions", {}).get(r) == "take"})
    return out


# ---------- копирование ----------

def snapshot_ok(path: Path) -> bool:
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        con.close()


def copy_one(src: Path, dst: Path, live: bool) -> str:
    """Скопировать через временный файл; вернуть контрольную сумму записанного."""
    os.makedirs(long(dst.parent), exist_ok=True)
    part = dst.with_name(dst.name + ".lc-part")
    if os.path.lexists(long(part)):
        os.unlink(long(part))
    if live:  # согласованный снимок средствами SQLite, а не копия открытого файла
        a = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True)
        b = sqlite3.connect(part)
        try:
            a.backup(b)
        finally:
            b.close()
            a.close()
        if not snapshot_ok(part):
            raise OSError("снимок базы не прошёл проверку")
    else:
        before = os.stat(long(src))
        shutil.copy2(long(src), long(part))
        after = os.stat(long(src))
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("файл изменялся во время копирования")
    digest = file_sha(part)
    os.replace(long(part), long(dst))
    return digest


def cmd_copy(old: Path, new: Path, inv: Inventory, j: dict) -> int:
    if daemon_running(old / "workflow" / "_watcher"):
        print("Перенос не начат: в старой папке работает фоновый обработчик. Нужна согласованная остановка.")
        return STOP
    if inv.errors:
        show("Перенос не начат: файлы недоступны (открыты в программе или нет доступа):", inv.errors)
        return STOP
    files = transfer_list(inv, j)
    done: dict[str, str] = j.setdefault("files", {})
    todo = {s: d for s, d in files.items() if not os.path.exists(long(new / d))}
    need = sum(os.stat(long(old / s)).st_size for s in todo)
    free = shutil.disk_usage(new).free
    if free < need * 1.05 + SPACE_RESERVE:
        print(f"Перенос не начат: нужно {size(need)} и запас, свободно {size(free)}.")
        return STOP

    tracked = set(git_paths(["ls-files", "-z"], new))
    j.update(old=str(old), state="copying")
    write_journal(new, j)
    failed: list[str] = []
    try:
        for s, d in files.items():
            src, dst = old / s, new / d
            try:
                if d in tracked:
                    failed.append(f"{d}: в новой версии это базовый файл")
                    continue
                if os.path.lexists(long(dst)):
                    here = file_sha(dst)
                    if s not in inv.snapshots and here == file_sha(src):
                        done[d] = here
                        continue
                    if done.get(d) != here:
                        failed.append(f"{d}: в новой папке уже есть другой файл, он не заменён")
                        continue
                done[d] = copy_one(src, dst, s in inv.snapshots)
            except (OSError, sqlite3.Error) as exc:
                failed.append(f"{d}: {getattr(exc, 'strerror', None) or exc}")
        if inv.external_profile:
            write_pointer(old, new, inv.external_profile)
    finally:
        j["state"] = "copied" if not failed and all(d in done for d in files.values()) else "incomplete"
        write_journal(new, j)
    if failed:
        show("Перенос не завершён, старая папка остаётся рабочей:", failed)
        return INCOMPLETE
    print(f"Перенесено файлов: {len(files)}. Дальше: verify.")
    return OK


def write_pointer(old: Path, new: Path, profile: Path) -> None:
    """Привязать тот же внешний профиль; профиль внутри старой папки — к его копии."""
    try:
        profile = new / profile.relative_to(old.resolve())
    except ValueError:
        pass
    (new / ".profile-path").write_text(str(profile), encoding="utf-8")


# ---------- проверка ----------

def path_mentions(new: Path, old: Path) -> list[str]:
    """Настройки, где записан путь старой папки. Значения не выводятся."""
    needles = {str(old).lower(), old.as_posix().lower(), str(old).replace("\\", "\\\\").lower()}
    found = []
    for base in (new / "profile" / "settings", new / ".claude", new / "profile"):
        if not base.is_dir():
            continue
        for p in base.iterdir():
            if p.is_file() and p.stat().st_size < 1_000_000:
                text = p.read_bytes().decode("utf-8", "replace").lower()
                if any(n in text for n in needles):
                    found.append(p.relative_to(new).as_posix())
    return found


def cmd_verify(old: Path, new: Path, inv: Inventory, j: dict) -> int:
    problems: list[str] = []
    done = j.get("files", {})
    files = transfer_list(inv, j)
    for s, d in files.items():
        try:
            if not os.path.lexists(long(new / d)):
                problems.append(f"{d}: не перенесён")
            elif s in inv.snapshots:
                if done.get(d) != file_sha(new / d) or not snapshot_ok(new / d):
                    problems.append(f"{d}: копия базы не прошла проверку")
            elif file_sha(old / s) != file_sha(new / d):
                problems.append(f"{d}: содержимое в папках различается")
        except (OSError, sqlite3.Error) as exc:
            problems.append(f"{d}: {getattr(exc, 'strerror', None) or exc}")
    problems += [f"{p}: недоступен в старой папке" for p in inv.errors]
    problems += [f"{p}: нужно решение юриста" for p in undecided(inv, j)]

    ignored = ignored_by_git(new, list(files.values()))
    visible = [d for s, d in files.items() if d not in ignored and s in inv.data]
    problems += [f"{d}: не исключён из Git" for d in visible]
    edits = git_paths(["diff", "--name-only", "-z", "HEAD"], new)
    problems += [f"{p}: базовый файл новой копии изменён" for p in edits]
    try:
        profile = resolve_profile_root(new)
        if not profile.is_dir():
            problems.append("профиль не найден")
        if inv.external_profile and not (new / ".profile-path").is_file():
            problems.append("внешний профиль не привязан")
    except ProfileRootError as exc:
        problems.append(str(exc))
    links = [new / ".agents" / "skills", new / ".claude" / "skills"]
    if not all(is_link(link) and source.same_path(link, new / "skills") for link in links):
        problems.append("навыки не подключены: запустить tools/setup_codex_skills.ps1")
    if daemon_running(old / "workflow" / "_watcher") and daemon_running(new / "workflow" / "_watcher"):
        problems.append("работают два фоновых обработчика, нужен один")

    j["state"] = "incomplete" if problems else "verified"
    write_journal(new, j)
    mentions = path_mentions(new, old)
    if mentions:
        show("В настройках записан путь старой папки (исправить, если новая папка останется под своим именем):", mentions)
    show_left(inv, j)
    if problems:
        show("Проверка не пройдена, работать продолжайте в старой папке:", problems)
        return INCOMPLETE
    print(f"Проверка пройдена: файлов {len(files)}, содержимое совпадает. Старая папка не изменялась: {old}")
    return OK


# ---------- вывод ----------

def size(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} ГБ" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.1f} МБ"


def show(title: str, items: list[str], limit: int = 60) -> None:
    print(title)
    for p in items[:limit]:
        print(f"  {p}")
    if len(items) > limit:
        print(f"  … и ещё {len(items) - limit}")


def show_left(inv: Inventory, j: dict) -> None:
    """Что есть только в старой папке: назвать до разговора о её судьбе."""
    left = [r for r in inv.to_decide if j.get("decisions", {}).get(r) == "leave"]
    if left:
        show("Осталось только в старой папке по решению юриста:", left)
    if inv.own_history:
        show("Не переносятся история Git и дополнительные рабочие копии старой папки:", inv.own_history)
    if inv.skipped:
        show("Не переносятся временные файлы и ярлыки:", inv.skipped, limit=15)


def cmd_plan(old: Path, inv: Inventory, j: dict) -> int:
    print(f"Старая папка: {source.identify(old).message}. Версия: {inv.version or 'не установлена'}")
    if j.get("state"):
        print(f"Переход уже начат, состояние: {j['state']}. Команда copy продолжит его.")
    groups: dict[str, list[int]] = {}
    for rel, n in inv.data.items():
        groups.setdefault(rel.split("/", 1)[0] if "/" in rel else "файлы в корне", []).append(n)
    print("Переносится:")
    for name, sizes in sorted(groups.items()):
        print(f"  {name}: файлов {len(sizes)}, {size(sum(sizes))}")
    if inv.external_profile:
        print(f"Внешний профиль остаётся на месте, привязка сохранится: {inv.external_profile}")
    if inv.snapshots:
        print(f"Открытых баз SQLite: {len(inv.snapshots)}, будут сняты согласованные копии")
    if daemon_running(old / "workflow" / "_watcher"):
        print("В старой папке работает фоновый обработчик: перед переносом его нужно остановить с согласия юриста.")
    if inv.errors:
        show("Недоступны:", inv.errors)
    show_left(inv, j)
    left = set(undecided(inv, j))
    if inv.edited:
        why = "ваши правки" if inv.version else "версия не установлена: это могут быть и правки, и отличия версий"
        show(f"Базовые файлы с отличиями ({why}):", inv.edited)
    if inv.unknown:
        show("Файлы неизвестного назначения:", inv.unknown)
    if inv.links:
        show("Ссылки на другие папки (их содержимое не копируется):", inv.links)
    if left:
        print(f"Нужно решение юриста по пунктам: {len(left)} (--take <путь>, --leave <путь>, --leave-rest).")
        return DECIDE
    return OK


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser(description="Переход со старой папки Legal Copilot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "copy", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--old", required=True, type=Path)
        if name == "copy":
            p.add_argument("--take", action="append", default=[], help="перенести файл неизвестного назначения")
            p.add_argument("--leave", action="append", default=[], help="оставить только в старой папке")
            p.add_argument("--leave-rest", action="store_true", help="остальное из списка решений оставить")
    args = ap.parse_args(argv)
    new, old = repo_root(), args.old.expanduser().absolute()
    try:
        here = source.identify(new)
        if here.state != source.MANAGED:
            print(f"Переход запускается из новой рабочей копии: {here.message}.")
            return WRONG_PLACE
        a, b = Path(os.path.realpath(old)), Path(os.path.realpath(new))
        if a == b or a in b.parents or b in a.parents:
            print("Старая и новая папки должны лежать отдельно друг от друга.")
            return WRONG_PLACE
        if not old.is_dir() or not source.looks_like_copilot(old):
            print("Указанная папка не похожа на Legal Copilot, перенос остановлен.")
            return WRONG_PLACE
        others = other_attempts(old, new)
        if others:
            show("Переход с этой папки уже начат в другой копии, продолжайте в ней:", [str(p) for p in others])
            return STOP
        j = read_journal(new)
        if j.get("old") and not source.same_path(Path(j["old"]), old):
            print("В эту копию уже переносится другая папка.")
            return STOP
        inv = take_inventory(old, new)
        if args.cmd == "plan":
            return cmd_plan(old, inv, j)
        if args.cmd == "verify":
            return cmd_verify(old, new, inv, j)
        errors = apply_decisions(inv, j, args.take, args.leave, args.leave_rest)
        if errors:
            show("Решения не приняты:", errors)
            return DECIDE
        if undecided(inv, j):
            show("Перенос не начат, нужно решение юриста:", undecided(inv, j))
            return DECIDE
        return cmd_copy(old, new, inv, j)
    except (GitError, ProfileRootError, OSError) as exc:
        print(f"Действие остановлено, старая папка не изменялась: {exc}")
        return STOP


if __name__ == "__main__":
    raise SystemExit(main())
