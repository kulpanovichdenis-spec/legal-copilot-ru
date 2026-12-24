#!/usr/bin/env python3
"""Ядро обновления legal-copilot из GitHub (origin/main).

    check             получить сведения и сравнить версии; рабочие файлы не меняются
    apply --to <SHA>  установить именно ту версию, которую показал check
    finish            повторить шаги после обновления (зависимости, проверка, привязки)
    rollback          вернуть код к версии до последнего обновления
    set-aside --path  сохранить копию мешающего файла и убрать его с пути обновления

Диалог и подтверждение ведёт skill self-update. Здесь правила безопасности:
только прямое продвижение истории; локальные файлы не затираются, в том числе
исключённые из Git; несогласованная версия не ставится.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__" and __package__ in (None, ""):
    _root = Path(__file__).resolve().parents[2]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from tools.profile.profile_lib import ProfileRootError, repo_root, resolve_profile_root
from tools.self_update import source
from tools.self_update.source import GitError, git_paths, git_text, is_link, run_git

OK, LOCAL_EDITS, NOT_FF, PARTIAL, OFFLINE, WRONG_PLACE, NOT_AGREED, CONFLICT, GIT_FAILED = 0, 2, 3, 4, 5, 6, 7, 8, 9

UPSTREAM = f"refs/remotes/origin/{source.BRANCH}"
# Служебные файлы репозитория: сами по себе не повод предлагать обновление.
SERVICE_FILES = {"statistics/traffic.csv"}
_TOP_DIRS = ("skills", "references", "templates", "tools")
_USER_DIRS = ("profile/", "workflow/")


# ---------- сравнение версий ----------

def group_changes(paths: list[str]) -> dict:
    groups: dict[str, list[str]] = {d: [] for d in _TOP_DIRS}
    groups["другое"] = []
    for p in paths:
        top = p.split("/", 1)[0]
        (groups[top] if top in groups else groups["другое"]).append(p)
    return {k: v for k, v in groups.items() if v}


def sha(repo: Path, ref: str) -> str:
    return git_text(["rev-parse", "--verify", f"{ref}^{{commit}}"], repo)


def describe(repo: Path, commit: str) -> str:
    return git_text(["show", "-s", "--format=%h от %cs", commit], repo)


def is_ancestor(repo: Path, old: str, new: str) -> bool:
    r = subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=repo, capture_output=True)
    if r.returncode not in (0, 1):
        raise GitError(source.scrub(r.stderr.decode("utf-8", "replace")).strip())
    return r.returncode == 0


def _related(repo: Path, a: str, b: str) -> bool:
    return bool(run_git(["merge-base", a, b], repo, check=False).strip())


def diff_paths(repo: Path, old: str, new: str, kinds: str = "") -> list[str]:
    extra = [f"--diff-filter={kinds}"] if kinds else []
    return git_paths(["diff", "--name-only", "--no-renames", "-z", *extra, old, new], repo)


def content_changes(paths: list[str]) -> list[str]:
    return [p for p in paths if p not in SERVICE_FILES]


# ---------- локальные файлы ----------

def tracked_edits(repo: Path) -> list[str]:
    return git_paths(["diff", "--name-only", "--no-renames", "-z", "HEAD"], repo)


def base_edits(edits: list[str]) -> list[str]:
    return [p for p in edits if not p.startswith(_USER_DIRS)]


def visible_untracked(repo: Path) -> set[str]:
    return set(git_paths(["ls-files", "--others", "--exclude-standard", "-z"], repo))


def local_conflicts(repo: Path, target: str, edits: list[str]) -> list[str]:
    """Локальные файлы, которые новая версия перезаписала бы или сделала отслеживаемыми.

    git status их не показывает, если они исключены из Git, поэтому сверяем сами
    каждый добавляемый путь с диском (и с файлом на месте нужной папки).
    """
    changed = diff_paths(repo, "HEAD", target)
    found = set(edits) & set(changed)
    tracked = {p.casefold() for p in git_paths(["ls-tree", "-r", "--name-only", "-z", "HEAD"], repo)}
    for path in diff_paths(repo, "HEAD", target, "A"):
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            part = "/".join(parts[:i])
            on_disk = repo / part
            if not os.path.lexists(on_disk):
                break
            if part.casefold() in tracked:  # файл базы: смену файла на папку сделает сам Git
                break
            if i == len(parts) or not on_disk.is_dir() or is_link(on_disk):
                found.add(part)
                break
    return sorted(found)


# ---------- журнал ----------

def read_journal(repo: Path) -> dict:
    try:
        return json.loads(source.state_file(repo, "update.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_journal(repo: Path, **fields) -> dict:
    data = {**read_journal(repo), **fields, "updated_at": dt.datetime.now().isoformat(timespec="seconds")}
    path = source.state_file(repo, "update.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return data


def unfinished(repo: Path) -> dict | None:
    """Обновление, у которого код уже новый, а последующие шаги не подтверждены."""
    j = read_journal(repo)
    return j if j.get("state") in {"applying", "partial"} and j.get("to") == sha(repo, "HEAD") else None


def save_copy(repo: Path, folder: Path, path: str) -> None:
    """Сверенная копия локального файла; OSError — оригинал трогать нельзя."""
    src, copy = repo / path, folder / path
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, copy)
    if copy.read_bytes() != src.read_bytes():
        raise OSError(f"{path}: копия не совпала с оригиналом")
    print(f"Копия сохранена: {copy.relative_to(repo).as_posix()}")


def backup_folder(repo: Path) -> Path:
    return repo / "workflow" / "_update_backup" / dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")


def restore_base(repo: Path, paths: list[str]) -> None:
    """Вернуть базовые файлы установленной версии. Имена буквальные: «x[1].md» — не шаблон."""
    if paths:
        run_git(["--literal-pathspecs", "checkout", "HEAD", "--pathspec-from-file=-", "--pathspec-file-nul"], repo,
                stdin="\0".join(paths).encode("utf-8", "surrogateescape"))


def interrupted(repo: Path) -> tuple[list[str], list[str]]:
    """Следы оборванной установки или возврата: (изменённые, добавленные) файлы.

    Перед записью update.py убедился, что эти пути свободны от правок юриста.
    """
    j = read_journal(repo)
    head = sha(repo, "HEAD")
    if j.get("state") in {"applying", "failed"} and head == j.get("from"):
        other = j["to"]
    elif j.get("state") == "rolling_back" and head == j.get("to"):
        other = j["from"]
    else:
        return [], []
    changed = set(diff_paths(repo, "HEAD", other))
    added = [p for p in diff_paths(repo, "HEAD", other, "A") if os.path.lexists(repo / p)]
    return [p for p in tracked_edits(repo) if p in changed and p not in added], added


def git_lock(repo: Path) -> Path:
    p = Path(git_text(["rev-parse", "--git-path", "index.lock"], repo))
    return p if p.is_absolute() else repo / p


def git_is_running() -> bool:
    if os.name != "nt":
        return subprocess.run(["pgrep", "-x", "git"], capture_output=True).returncode == 0
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"], capture_output=True)
    return r.returncode != 0 or b"git.exe" in r.stdout.lower()


def undo_interrupted(repo: Path) -> bool:
    """Вернуть файлы установленной версии после обрыва. Недописанные файлы сначала копируются."""
    try:
        lock = git_lock(repo)
        if lock.exists():
            # Свежая блокировка может принадлежать другой программе; занятую Windows удалить не даст.
            if time.time() - lock.stat().st_mtime < 60 and git_is_running():
                raise OSError("Git ещё работает в другой программе")
            lock.unlink()  # осталась от оборванной команды
        edited, added = interrupted(repo)
        occupied = [p for p in edited + added if (repo / p).is_dir()]
        if occupied:
            raise OSError("на месте файла папка, её переносит юрист: " + ", ".join(occupied))
        j = read_journal(repo)
        known = set()
        for ref in (j["from"], j["to"]):
            known |= {i.split("\t", 1)[0].split()[2] for i in git_paths(["ls-tree", "-r", "-z", ref], repo)}
        folder = backup_folder(repo)
        for p in edited + added:
            if (repo / p).exists() and git_text(["hash-object", f"--path={p}", "--", p], repo) not in known:
                save_copy(repo, folder, p)
        run_git(["reset", "-q"], repo)  # только индекс, файлы не меняются
        restore_base(repo, edited)
        for p in added:
            (repo / p).unlink()
    except (GitError, OSError) as exc:
        if read_journal(repo).get("state") == "applying":
            write_journal(repo, state="failed")
        print(f"Файлы установленной версии вернуть не удалось: {exc}")
        print("Закрыть программы, где открыты файлы Copilot, и повторить: python tools/self_update/update.py rollback")
        return False
    write_journal(repo, state="partial" if j["state"] == "rolling_back" else "cancelled")
    return True


# ---------- вывод ----------

def show(title: str, items: list[str], limit: int = 40) -> None:
    print(title)
    for p in items[:limit]:
        print(f"  {p}")
    if len(items) > limit:
        print(f"  … и ещё {len(items) - limit}")


def report_partial(j: dict, problems: list[str]) -> None:
    print("ОБНОВЛЕНИЕ ВЫПОЛНЕНО ЧАСТИЧНО: " + "; ".join(problems) + ".")
    print(f"Код уже новый ({j['to'][:10]}), прежняя версия {j['from'][:10]} записана в локальном журнале.")
    print("Повторить незавершённые шаги: python tools/self_update/update.py finish")
    print("Вернуть прежний код (с согласия юриста): python tools/self_update/update.py rollback")
    print("Возврат кода не отменяет установку библиотек Python.")


def report_blockers(edits: list[str], conflicts: list[str]) -> int:
    if edits:
        show("Есть ваши изменения в базовых файлах, установка остановлена:", edits)
    if conflicts:
        show("Новая версия затронула бы ваши локальные файлы, установка остановлена:", conflicts)
    if edits or conflicts:
        print("Когда юрист решит судьбу файла: python tools/self_update/update.py set-aside --path <файл>")
    return LOCAL_EDITS if edits else CONFLICT if conflicts else OK


def blockers(repo: Path, target: str) -> int:
    edits = tracked_edits(repo)
    rc = report_blockers(base_edits(edits), local_conflicts(repo, target, edits))
    try:
        resolve_profile_root(repo)
    except ProfileRootError as exc:
        print(f"Установка остановлена: {exc}.")
        return rc or CONFLICT
    return rc


# ---------- команды ----------

def preflight(repo: Path) -> int:
    place = source.identify(repo)
    if place.state != source.MANAGED:
        print(f"Обновление остановлено: {place.message}.")
        if place.state in {source.NO_HISTORY, source.PREVIOUS_SOURCE}:
            print("Нужен однократный переход: INSTALL-SPLIT.md, раздел «Переход со старой папки».")
        else:
            print("Источник, ветка и история автоматически не исправляются.")
        return WRONG_PLACE
    return OK


def fetch(repo: Path) -> int:
    try:
        run_git(["fetch", "--quiet", "origin", f"+refs/heads/{source.BRANCH}:{UPSTREAM}"], repo)
        return OK
    except GitError as exc:
        print("Проверить актуальность не удалось: источник обновлений недоступен. Рабочие файлы не менялись.")
        print(f"Ответ Git: {exc}")
        return OFFLINE


def report_interrupted(repo: Path) -> bool:
    if not any(interrupted(repo)):
        return False
    print("ПРОШЛАЯ УСТАНОВКА ИЛИ ВОЗВРАТ ПРЕРВАЛИСЬ ПРИ ЗАПИСИ ФАЙЛОВ. Это не правки юриста.")
    print("Вернуть прежнюю версию: python tools/self_update/update.py rollback, затем повторить check.")
    return True


def cmd_check(repo: Path) -> int:
    j = unfinished(repo)
    if j:
        report_partial(j, j.get("problems") or ["установка прервалась до проверки"])
    if report_interrupted(repo):
        return PARTIAL
    rc = fetch(repo)
    if rc:
        return rc
    head, tip = sha(repo, "HEAD"), sha(repo, UPSTREAM)
    print(f"Установлено: {describe(repo, head)}")
    if is_ancestor(repo, tip, head):
        print("Обновлений Legal Copilot нет.")
        return OK
    diverged = not is_ancestor(repo, head, tip)
    base = git_text(["merge-base", head, tip], repo) if _related(repo, head, tip) else head
    changed = content_changes(diff_paths(repo, base, tip))
    if not changed:
        print("Обновлений Legal Copilot нет.")
        return OK

    print(f"Доступно: {describe(repo, tip)}")
    print(f"Библиотеки Python: {'меняются' if 'requirements.txt' in changed else 'без изменений'}")
    for grp, items in group_changes(changed).items():
        show(f"[{grp}] файлов: {len(items)}", items)
    print(f"Содержание изменений: git diff {base[:10]} {tip[:10]} -- <путь>")
    write_journal(repo, checked_from=head, checked_to=tip)
    if diverged:
        print("История разошлась: в этой копии есть свои коммиты. Установка остановлена, нужен разбор.")
        return NOT_FF
    rc = blockers(repo, tip)
    if rc:
        return rc
    print("Конфликтов с локальными файлами нет.")
    print(f"После согласия юриста: python tools/self_update/update.py apply --to {tip}")
    return OK


def cmd_apply(repo: Path, agreed: str | None) -> int:
    j = read_journal(repo)
    target = j.get("checked_to", "")
    if not agreed or len(agreed) < 7 or not target.startswith(agreed.lower()):
        print("Не установлено: эта версия не проверялась. Сначала check, затем согласие юриста и apply --to <SHA>.")
        return NOT_AGREED
    rc = fetch(repo)
    if rc:
        return rc
    head, tip = sha(repo, "HEAD"), sha(repo, UPSTREAM)
    if head == target:
        print("Эта версия уже установлена.")
        return cmd_finish(repo) if unfinished(repo) else OK
    if head != j.get("checked_from"):
        print("Не установлено: установленная версия изменилась после проверки. Новое сравнение:")
        cmd_check(repo)
        return NOT_AGREED
    if not is_ancestor(repo, target, tip) or content_changes(diff_paths(repo, target, tip)):
        print("Не установлено: после согласования вышла другая версия. Новое сравнение:")
        cmd_check(repo)
        return NOT_AGREED
    if not is_ancestor(repo, head, target):
        print("Не установлено: история разошлась, нужен разбор.")
        return NOT_FF
    rc = blockers(repo, target)
    if rc:
        return rc

    seen = visible_untracked(repo)
    write_journal(repo, **{"from": head, "to": target, "state": "applying", "problems": []})
    try:
        run_git(["merge", "--ff-only", "--no-overwrite-ignore", target], repo)
    except GitError as exc:
        moved = sha(repo, "HEAD") == target
        write_journal(repo, state="partial" if moved else "failed", problems=["Git сообщил об ошибке"])
        print(f"Git остановил установку: {exc}")
        if moved:
            report_partial(read_journal(repo), ["Git сообщил об ошибке"])
            return PARTIAL
        if undo_interrupted(repo):
            print("Обновление не установлено, прежняя версия на месте.")
            return GIT_FAILED
        return PARTIAL
    print(f"Код обновлён: {describe(repo, head)} → {describe(repo, target)}")
    exposed = sorted(visible_untracked(repo) - seen)
    if exposed:
        show("Внимание: новая версия перестала исключать из Git локальные файлы:", exposed)
    # Дальше работает код новой версии: в памяти этого процесса ещё старый.
    r = subprocess.run([sys.executable, str(repo / "tools" / "self_update" / "update.py"), "finish"], cwd=repo)
    if r.returncode not in (OK, PARTIAL):
        j = write_journal(repo, state="partial", problems=["шаги после обновления не запустились"])
        report_partial(j, j["problems"])
        return PARTIAL
    return r.returncode


def _tail(r: subprocess.CompletedProcess) -> str:
    lines = (r.stderr or r.stdout or "").strip().splitlines()
    return source.scrub(lines[-1]) if lines else "без сообщения"


def _run_py(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, *args], cwd=repo, capture_output=True,
                          encoding="utf-8", errors="replace", env=env)


def install_deps(repo: Path) -> subprocess.CompletedProcess:
    return _run_py(repo, "-m", "pip", "install", "-r", "requirements.txt")


def run_smoke(repo: Path) -> subprocess.CompletedProcess:
    return _run_py(repo, "tests/doc_ingest_smoke.py")


def run_relink(repo: Path) -> dict:
    from tools.profile.relink import relink
    return relink()


def watcher_running(repo: Path) -> bool:
    from tools.watch.core import daemon_running
    from tools.watch.paths import main_checkout_root
    return daemon_running(main_checkout_root(repo) / "workflow" / "_watcher")


def cmd_finish(repo: Path) -> int:
    if report_interrupted(repo):
        return PARTIAL
    j = read_journal(repo)
    head = sha(repo, "HEAD")
    if j.get("to") != head or j.get("state") not in {"applying", "partial"}:
        print("Незавершённого обновления нет.")
        return OK
    changed = diff_paths(repo, j["from"], head)
    problems = []
    if "requirements.txt" in changed:
        r = install_deps(repo)
        print("Библиотеки Python:", "установлены" if r.returncode == 0 else f"ОШИБКА ({_tail(r)})")
        if r.returncode:
            problems.append("библиотеки не установились")
    r = run_smoke(repo)
    print("Быстрая проверка:", "пройдена" if r.returncode == 0 else f"ОШИБКА ({_tail(r)})")
    if r.returncode:
        problems.append("быстрая проверка не прошла")
    try:
        rep = run_relink(repo)
        print(f"Профиль: своих навыков {rep['skills']}, заметок {rep['overrides']}, шаблонов {rep['templates']}")
        # Навык исчез именно в этом обновлении — незавершённость; висело раньше — напоминание.
        lost = [d for d in rep["dangling"] if run_git(["ls-tree", j["from"], f"skills/{d}/SKILL.md"], repo)]
        if lost:
            problems.append("заметки к исчезнувшим навыкам: " + ", ".join(lost))
        older = [d for d in rep["dangling"] if d not in lost]
        if older:
            show("Заметки, для которых и раньше не было базового навыка:", older)
    except (OSError, ValueError, RuntimeError) as exc:
        problems.append(f"профиль не привязан: {exc}")
    if any(p.startswith("tools/") for p in changed) and watcher_running(repo):
        print("Фоновый обработчик папок ещё работает на прежнем коде: предложить юристу перезапуск.")
    mixed = sorted(set(tracked_edits(repo)) & set(changed))
    if mixed:
        show("Файлы новой версии на диске отличаются от установленных:", mixed)
        problems.append("часть базовых файлов изменена")
    j = write_journal(repo, state="partial" if problems else "done", problems=problems)
    if problems:
        report_partial(j, problems)
        return PARTIAL
    print(f"Обновление завершено: {describe(repo, j['from'])} → {describe(repo, head)}")
    return OK


def cmd_set_aside(repo: Path, paths: list[str]) -> int:
    """Копия в workflow/_update_backup (исключена из Git), сверка, затем освобождение пути."""
    j = read_journal(repo)
    targets = {j.get("checked_to")} | ({j.get("from")} if j.get("to") == sha(repo, "HEAD") else set())
    edits = tracked_edits(repo)
    blocking = set(base_edits(edits))
    for target in targets - {None}:
        blocking |= set(local_conflicts(repo, target, edits))
    folder = backup_folder(repo)
    try:
        for path in (p.replace("\\", "/") for p in paths):
            src = repo / path
            if path not in blocking:
                print(f"{path}: этот файл обновлению не мешает, он не тронут.")
                return NOT_AGREED
            if src.is_dir() or is_link(src):
                print(f"{path}: это папка или ссылка, её переносит юрист вручную. Она не тронута.")
                return CONFLICT
            if src.exists():
                save_copy(repo, folder, path)
            if path in edits:
                restore_base(repo, [path])
            else:
                src.unlink()
    except OSError as exc:
        print(f"Файл не убран (открыт в программе или нет доступа): {exc}")
        return CONFLICT
    print("Теперь повторить check.")
    return OK


def cmd_rollback(repo: Path) -> int:
    if any(interrupted(repo)):
        if not undo_interrupted(repo):
            return PARTIAL
        if read_journal(repo).get("state") == "cancelled":
            print("Прерванная установка отменена, прежняя версия на месте.")
            return OK
    j = read_journal(repo)
    if j.get("state") not in {"applying", "partial", "done", "rolling_back"} or j.get("to") != sha(repo, "HEAD"):
        print("Возвращать нечего: последнее обновление в журнале не совпадает с установленной версией.")
        return NOT_AGREED
    edits = tracked_edits(repo)
    rc = report_blockers(base_edits(edits), local_conflicts(repo, j["from"], edits))
    if rc:
        return rc
    # --keep, а не --hard: при расхождении с локальной правкой Git остановится, а не сотрёт её.
    write_journal(repo, state="rolling_back")
    try:
        run_git(["reset", "--keep", j["from"]], repo)
    except GitError as exc:
        print(f"Вернуть прежнюю версию не удалось: {exc}")
        print("Закрыть программы, где открыты файлы Copilot, и повторить: python tools/self_update/update.py rollback")
        return PARTIAL
    write_journal(repo, state="rolled_back")
    r = _run_py(repo, "tools/profile/relink.py")
    print(f"Код возвращён к версии {describe(repo, j['from'])}. Установленные библиотеки Python не откатывались.")
    if r.returncode:
        print(f"Профиль не привязан: {_tail(r)}. Повторить: python tools/profile/relink.py")
        return PARTIAL
    return OK


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser(description="Обновление Legal Copilot из GitHub")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("apply").add_argument("--to", help="SHA версии, показанной check и согласованной юристом")
    sub.add_parser("finish")
    sub.add_parser("rollback")
    sub.add_parser("set-aside").add_argument("--path", action="append", required=True)
    args = ap.parse_args(argv)
    repo = repo_root()
    try:
        rc = preflight(repo)
        if rc:
            return rc
        if args.cmd == "check":
            return cmd_check(repo)
        if args.cmd == "apply":
            return cmd_apply(repo, args.to)
        if args.cmd == "set-aside":
            return cmd_set_aside(repo, args.path)
        return cmd_finish(repo) if args.cmd == "finish" else cmd_rollback(repo)
    except GitError as exc:
        print(f"Git сообщил об ошибке, действие остановлено: {exc}")
        try:
            j = unfinished(repo)
        except GitError:
            j = None
        if j:
            report_partial(j, ["Git сообщил об ошибке"])
            return PARTIAL
        return GIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
