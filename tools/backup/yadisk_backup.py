#!/usr/bin/env python3
"""Бэкап рабочих данных legal-copilot в Яндекс Диск по WebDAV.

Каждый запуск — полный зашифрованный архив 7-Zip (AES-256, имена файлов тоже
скрыты), загружаемый в отдельную датированную папку. На каждый состав хранится
не более N последних полных бэкапов (по умолчанию 3): после успешной загрузки
нового самый старый удаляется.

Составы (scope):
    all      — workflow, profile, снимок SQLite-баз Overlay, память агента;
    work     — workflow и profile;
    profile  — только profile.

Настройки (секреты — в profile/settings/secrets.env, не в git):
    YANDEX_WEBDAV_USER        логин Яндекса;
    YANDEX_WEBDAV_PASSWORD    пароль приложения «Файлы (WebDAV)»;
    BACKUP_ARCHIVE_PASSWORD   пароль шифрования архива;
    YANDEX_WEBDAV_URL         необязательно, по умолчанию https://webdav.yandex.ru;
    BACKUP_REMOTE_ROOT        необязательно, по умолчанию Backups/legal-copilot.

Команды:
    check                 — настройки, 7-Zip, соединение и свободное место;
    plan  --scope S       — что войдёт в архив и сколько весит, без загрузки;
    run   --scope S       — собрать, загрузить, проверить, применить хранение;
    list                  — какие бэкапы лежат на диске.

Пароли не печатаются. Восстановление: скачать папку бэкапа, открыть *.7z.001
в 7-Zip, ввести пароль шифрования.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

if __name__ == "__main__" and __package__ in (None, ""):
    _root = Path(__file__).resolve().parents[2]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from tools.profile.profile_lib import profile_root, repo_root

SCOPES = {
    "all": ("workflow", "profile", "sqlite_snapshot", "agent_memory"),
    "work": ("workflow", "profile"),
    "profile": ("profile",),
}
SCOPE_TITLES = {
    "all": "всё (workflow, profile, снимок баз, память агента)",
    "work": "workflow и profile",
    "profile": "только profile",
}
DEFAULT_URL = "https://webdav.yandex.ru"
DEFAULT_ROOT = "Backups/legal-copilot"
DEFAULT_KEEP = 3
DEFAULT_VOLUME = "1g"
STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
PARTIAL_SUFFIX = ".partial"
SEVEN_ZIP_CANDIDATES = (
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "7-Zip" / "7z.exe",
)
DAV_NS = {"d": "DAV:"}


class BackupError(RuntimeError):
    pass


# ---------------------------------------------------------------- settings

def parse_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[name] = value
    return values


def load_settings(profile: Path | None = None, environ: dict | None = None) -> dict[str, str]:
    """Тот же порядок, что у Overlay: env процесса > secrets.env > local.env."""
    profile = profile or profile_root()
    values = parse_env_file(profile / "settings" / "local.env")
    values.update(parse_env_file(profile / "settings" / "secrets.env"))
    values.update(dict(os.environ if environ is None else environ))
    return values


@dataclass
class Config:
    url: str
    user: str
    password: str
    archive_password: str
    remote_root: str

    @classmethod
    def from_settings(cls, s: dict[str, str]) -> "Config":
        missing = [k for k in ("YANDEX_WEBDAV_USER", "YANDEX_WEBDAV_PASSWORD", "BACKUP_ARCHIVE_PASSWORD") if not s.get(k)]
        if missing:
            raise BackupError(
                "Не заданы настройки: " + ", ".join(missing)
                + ". Впишите их в profile/settings/secrets.env (см. tools/backup/README.md)."
            )
        return cls(
            url=s.get("YANDEX_WEBDAV_URL", DEFAULT_URL).rstrip("/"),
            user=s["YANDEX_WEBDAV_USER"],
            password=s["YANDEX_WEBDAV_PASSWORD"],
            archive_password=s["BACKUP_ARCHIVE_PASSWORD"],
            remote_root=s.get("BACKUP_REMOTE_ROOT", DEFAULT_ROOT).strip("/"),
        )


# ---------------------------------------------------------------- sources

def claude_memory_dir(repo: Path, home: Path | None = None) -> Path:
    home = home or Path.home()
    slug = re.sub(r"[:\\/]", "-", str(repo))
    return home / ".claude" / "projects" / slug / "memory"


def resolve_sources(scope: str, settings: dict[str, str], repo: Path | None = None,
                    profile: Path | None = None, home: Path | None = None) -> list[tuple[str, Path]]:
    if scope not in SCOPES:
        raise BackupError(f"Неизвестный состав {scope!r}; допустимо: {', '.join(SCOPES)}")
    repo = repo or repo_root()
    profile = profile or profile_root()
    known = {
        "workflow": repo / "workflow",
        "profile": profile,
        "agent_memory": claude_memory_dir(repo, home),
    }
    snap = settings.get("LEGAL_COPILOT_SQLITE_SNAPSHOT_DIR")
    if snap:
        known["sqlite_snapshot"] = Path(snap)
    out = []
    for label in SCOPES[scope]:
        path = known.get(label)
        if path is None:
            raise BackupError(f"Не задан путь для {label} (LEGAL_COPILOT_SQLITE_SNAPSHOT_DIR в local.env)")
        if not path.is_dir():
            raise BackupError(f"Папка для {label} не найдена: {path}")
        out.append((label, path))
    return out


def measure(path: Path) -> tuple[int, int]:
    files = size = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.name.startswith("~$"):
            files += 1
            try:
                size += p.stat().st_size
            except OSError:
                pass
    return files, size


def human(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.1f} {unit}" if unit != "Б" else f"{int(n)} Б"
        n /= 1024
    return f"{n:.1f} ГБ"


# ---------------------------------------------------------------- retention

def select_to_delete(names: list[str], keep: int, current: str | None = None) -> list[str]:
    """Что удалить в папке состава: лишние старые полные бэкапы и брошенные .partial."""
    complete = sorted(n for n in names if STAMP_RE.match(n))
    stale = sorted(n for n in names if n.endswith(PARTIAL_SUFFIX) and n != current
                   and STAMP_RE.match(n[: -len(PARTIAL_SUFFIX)]))
    excess = complete[: max(0, len(complete) - keep)]
    return excess + stale


# ---------------------------------------------------------------- archive

def find_7z() -> Path:
    found = shutil.which("7z")
    if found:
        return Path(found)
    for c in SEVEN_ZIP_CANDIDATES:
        if c.exists():
            return c
    raise BackupError("7-Zip (7z.exe) не найден")


def build_archive(sources: list[tuple[str, Path]], out_dir: Path, base: str,
                  password: str, volume: str | None) -> tuple[list[Path], int]:
    seven = find_7z()
    archive = out_dir / f"{base}.7z"
    cmd = [str(seven), "a", "-t7z", "-mx=1", "-mhe=on", f"-p{password}", "-ssw",
           "-xr!~$*", "-bso0", "-bsp1"]
    if volume:
        cmd.append(f"-v{volume}")
    cmd.append(str(archive))
    cmd += [str(p) for _, p in sources]
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace")
    # 0 — без замечаний, 1 — предупреждения (напр. файл занят), >=2 — ошибка
    if proc.returncode >= 2:
        raise BackupError(f"7-Zip завершился с кодом {proc.returncode}: {proc.stderr.strip()[:500]}")
    parts = sorted(out_dir.glob(f"{base}.7z*"))
    if not parts:
        raise BackupError("7-Zip не создал архив")
    return parts, proc.returncode


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- webdav

class ProgressFile:
    def __init__(self, path: Path, label: str):
        self._f = path.open("rb")
        self._size = path.stat().st_size
        self._done = 0
        self._label = label
        self._last = 0.0

    def __len__(self) -> int:
        return self._size

    def read(self, n: int = -1) -> bytes:
        data = self._f.read(n if n and n > 0 else 1024 * 1024)
        self._done += len(data)
        now = time.monotonic()
        if now - self._last > 15 or self._done >= self._size:
            self._last = now
            pct = 100 * self._done / self._size if self._size else 100
            print(f"  {self._label}: {pct:5.1f}% ({human(self._done)} из {human(self._size)})", flush=True)
        return data

    def close(self) -> None:
        self._f.close()


def parse_propfind(xml_text: str, base_path: str) -> list[dict]:
    """Разобрать ответ PROPFIND Depth:1 в список дочерних элементов."""
    root = ET.fromstring(xml_text)
    base_norm = unquote(base_path).rstrip("/")
    items = []
    for resp in root.findall("d:response", DAV_NS):
        href = unquote(urlparse(resp.findtext("d:href", default="", namespaces=DAV_NS)).path).rstrip("/")
        if href == base_norm:
            continue
        prop = resp.find("d:propstat/d:prop", DAV_NS)
        is_dir = prop is not None and prop.find("d:resourcetype/d:collection", DAV_NS) is not None
        length = prop.findtext("d:getcontentlength", default="", namespaces=DAV_NS) if prop is not None else ""
        items.append({
            "name": href.rsplit("/", 1)[-1],
            "is_dir": is_dir,
            "size": int(length) if length.isdigit() else None,
        })
    return items


class WebDav:
    def __init__(self, cfg: Config):
        import requests  # локальный импорт: тесты разбора не требуют сети

        self.base = cfg.url
        self.s = requests.Session()
        self.s.auth = (cfg.user, cfg.password)
        self.s.headers["User-Agent"] = "legal-copilot-backup"

    def _url(self, path: str) -> str:
        return f"{self.base}/{quote(path.strip('/'))}"

    def _check(self, r, what: str, ok=(200, 201, 204, 207)):
        if r.status_code == 401:
            raise BackupError("Яндекс отклонил логин или пароль приложения (401)")
        if r.status_code == 507:
            raise BackupError("На Яндекс Диске не хватает места (507)")
        if r.status_code not in ok:
            raise BackupError(f"{what}: HTTP {r.status_code}")
        return r

    def list(self, path: str) -> list[dict]:
        r = self.s.request("PROPFIND", self._url(path), headers={"Depth": "1"}, timeout=60)
        if r.status_code == 404:
            return []
        self._check(r, f"PROPFIND {path}")
        return parse_propfind(r.text, urlparse(self._url(path)).path)

    def quota(self) -> tuple[int | None, int | None]:
        body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop>'
                '<d:quota-available-bytes/><d:quota-used-bytes/></d:prop></d:propfind>')
        r = self.s.request("PROPFIND", self._url(""), data=body,
                           headers={"Depth": "0", "Content-Type": "application/xml"}, timeout=60)
        self._check(r, "PROPFIND quota")
        root = ET.fromstring(r.text)
        avail = root.findtext(".//d:quota-available-bytes", default="", namespaces=DAV_NS)
        used = root.findtext(".//d:quota-used-bytes", default="", namespaces=DAV_NS)
        return (int(avail) if avail.isdigit() else None, int(used) if used.isdigit() else None)

    def mkdirs(self, path: str) -> None:
        acc = ""
        for part in path.strip("/").split("/"):
            acc = f"{acc}/{part}" if acc else part
            r = self.s.request("MKCOL", self._url(acc), timeout=60)
            if r.status_code not in (201, 405):  # 405 — уже существует
                self._check(r, f"MKCOL {acc}", ok=(201,))

    def put(self, local: Path, remote: str, attempts: int = 3) -> None:
        for i in range(1, attempts + 1):
            body = ProgressFile(local, local.name)
            try:
                r = self.s.put(self._url(remote), data=body, timeout=(60, 1800))
                self._check(r, f"PUT {local.name}", ok=(200, 201, 202, 204))
                return
            except BackupError as exc:
                if "401" in str(exc) or "507" in str(exc) or i == attempts:
                    raise
                print(f"  повтор {i + 1}/{attempts}: {exc}", flush=True)
            except Exception as exc:  # обрыв связи и т. п.
                if i == attempts:
                    raise BackupError(f"Загрузка {local.name} не удалась: {exc}") from exc
                print(f"  повтор {i + 1}/{attempts}: {type(exc).__name__}", flush=True)
            finally:
                body.close()
            time.sleep(10 * i)

    def move(self, src: str, dst: str) -> None:
        r = self.s.request("MOVE", self._url(src),
                           headers={"Destination": self._url(dst), "Overwrite": "F"}, timeout=300)
        self._check(r, f"MOVE {src}", ok=(201, 204))

    def delete(self, path: str) -> None:
        r = self.s.request("DELETE", self._url(path), timeout=300)
        if r.status_code != 404:
            self._check(r, f"DELETE {path}", ok=(200, 202, 204))


# ---------------------------------------------------------------- commands

def cmd_check(args) -> int:
    settings = load_settings()
    cfg = Config.from_settings(settings)
    print(f"7-Zip: {find_7z()}")
    dav = WebDav(cfg)
    avail, used = dav.quota()
    print(f"Яндекс Диск: вход выполнен ({cfg.user}); занято {human(used or 0)}, свободно "
          f"{human(avail) if avail is not None else 'нет данных'}")
    print(f"Папка бэкапов: {cfg.remote_root}")
    return 0


def cmd_plan(args) -> int:
    settings = load_settings()
    sources = resolve_sources(args.scope, settings)
    total = 0
    print(f"Состав «{args.scope}»: {SCOPE_TITLES[args.scope]}")
    for label, path in sources:
        files, size = measure(path)
        total += size
        print(f"  {label:16} {human(size):>10}  {files} файлов  {path}")
    print(f"  {'итого':16} {human(total):>10} (до сжатия)")
    return 0


def cmd_list(args) -> int:
    cfg = Config.from_settings(load_settings())
    dav = WebDav(cfg)
    for scope in SCOPES:
        items = [i for i in dav.list(f"{cfg.remote_root}/{scope}") if i["is_dir"]]
        names = sorted(i["name"] for i in items)
        print(f"{scope}: " + (", ".join(names) if names else "нет бэкапов"))
    return 0


def cmd_run(args) -> int:
    settings = load_settings()
    cfg = Config.from_settings(settings)
    sources = resolve_sources(args.scope, settings)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    scope_dir = f"{cfg.remote_root}/{args.scope}"
    partial = f"{stamp}{PARTIAL_SUFFIX}"
    base = f"legal-copilot-{args.scope}-{stamp}"

    dav = WebDav(cfg)
    dav.list(cfg.remote_root)  # ранняя проверка логина до долгой упаковки

    work = Path(tempfile.gettempdir()) / "legal-copilot-backup" / stamp
    work.mkdir(parents=True, exist_ok=True)
    try:
        print(f"[1/4] Упаковка: {SCOPE_TITLES[args.scope]}", flush=True)
        t0 = time.monotonic()
        parts, rc = build_archive(sources, work, base, cfg.archive_password, args.volume or None)
        warn = " (7-Zip сообщил о пропущенных или занятых файлах)" if rc == 1 else ""
        total = sum(p.stat().st_size for p in parts)
        print(f"      архив {human(total)}, частей {len(parts)}, {time.monotonic() - t0:.0f} с{warn}", flush=True)

        manifest = {
            "scope": args.scope,
            "created": stamp,
            "sources": [{"label": label, "path": str(path)} for label, path in sources],
            "parts": [{"name": p.name, "size": p.stat().st_size, "sha256": sha256(p)} for p in parts],
            "seven_zip_exit_code": rc,
            "restore": "Скачать все части, открыть *.7z.001 (или *.7z) в 7-Zip, ввести пароль шифрования.",
        }
        man_path = work / "manifest.json"
        man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        print(f"[2/4] Загрузка в {scope_dir}/{partial}", flush=True)
        dav.mkdirs(f"{scope_dir}/{partial}")
        for p in [*parts, man_path]:
            dav.put(p, f"{scope_dir}/{partial}/{p.name}")

        print("[3/4] Проверка размеров на диске", flush=True)
        expected = {p.name: p.stat().st_size for p in [*parts, man_path]}
        for attempt in range(6):
            remote = {i["name"]: i["size"] for i in dav.list(f"{scope_dir}/{partial}") if not i["is_dir"]}
            bad = [n for n, sz in expected.items() if remote.get(n) != sz]
            if not bad:
                break
            time.sleep(10)
        else:
            raise BackupError(f"После загрузки не совпали размеры: {', '.join(bad)}. Бэкап оставлен как {partial}.")
        dav.move(f"{scope_dir}/{partial}", f"{scope_dir}/{stamp}")

        print(f"[4/4] Хранение: не более {args.keep} бэкапов состава «{args.scope}»", flush=True)
        names = [i["name"] for i in dav.list(scope_dir) if i["is_dir"]]
        for name in select_to_delete(names, args.keep, current=None):
            dav.delete(f"{scope_dir}/{name}")
            print(f"      удалён {name}", flush=True)
        print(f"Готово: {scope_dir}/{stamp} ({human(total)})", flush=True)
        return 0
    finally:
        if not args.keep_local:
            shutil.rmtree(work, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap =argparse.ArgumentParser(description="Бэкап legal-copilot в Яндекс Диск (WebDAV)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("list")
    for name in ("plan", "run"):
        p = sub.add_parser(name)
        p.add_argument("--scope", required=True, choices=list(SCOPES))
        if name == "run":
            p.add_argument("--keep", type=int, default=DEFAULT_KEEP)
            p.add_argument("--volume", default=DEFAULT_VOLUME, help="размер части, напр. 1g; пусто — одним файлом")
            p.add_argument("--keep-local", action="store_true", help="не удалять локальный архив после загрузки")
    args = ap.parse_args(argv)
    if getattr(args, "keep", 1) < 1:
        ap.error("--keep должен быть не меньше 1")
    handlers = {"check": cmd_check, "plan": cmd_plan, "list": cmd_list, "run": cmd_run}
    try:
        return handlers[args.cmd](args)
    except BackupError as exc:
        print(f"ОШИБКА: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
