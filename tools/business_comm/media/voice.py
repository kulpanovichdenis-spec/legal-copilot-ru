#!/usr/bin/env python3
"""Озвучка колоды: тексты по слайдам, docx для правок юриста, контроль устаревших клипов.

Файлы в папке озвучки (обычно <колода>/media/):
  scripts/NN.txt        — текст клипа NN (00 — титул)
  voiceover.json        — [{n, title, file, text, words, text_sha1, est_sec}]
  audio_manifest.json   — пишет тот, кто озвучивает: {"clips": [{"file": "NN.mp3", "text_sha1": "..."}]}
docx юриста не перезаписывается: правки забираются командой pull.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import yaml

WPM = 115  # слов в минуту для русской дикторской речи; уточняется по факту готового видео
HEAD_RE = re.compile(r"^\s*(\d{1,2})\s*[.)]\s*(.*)$")
SERVICE_RE = re.compile(r"^\s*(Файл:|\[для юриста|ЧЕРНОВИК)", re.IGNORECASE)


def sha1(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _entry(n: int, title: str, text: str, ext: str) -> dict:
    text = re.sub(r"\s+", " ", text).strip()
    w = words(text)
    return {"n": n, "title": title, "file": f"{n:02d}.{ext}", "text": text, "words": w,
            "text_sha1": sha1(text), "est_sec": round(w / WPM * 60)}


def load_spec(path: str | Path) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    clips = data.get("clips") or []
    if not clips:
        raise ValueError("voiceover.yaml: нужен список clips: [{n, title, text}]")
    ns = [c["n"] for c in clips]
    if ns != list(range(len(clips))):
        raise ValueError(f"voiceover.yaml: номера клипов должны идти 0..{len(clips) - 1} по порядку слайдов, сейчас {ns}")
    return data


def write(entries: list[dict], out_dir: str | Path) -> None:
    out = Path(out_dir)
    (out / "scripts").mkdir(parents=True, exist_ok=True)
    for old in (out / "scripts").glob("[0-9][0-9].txt"):
        if int(old.stem) >= len(entries):
            old.unlink()
    for en in entries:
        (out / "scripts" / f"{en['n']:02d}.txt").write_text(en["text"] + "\n", encoding="utf-8")
    (out / "voiceover.json").write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def build(spec_path: str | Path, out_dir: str | Path, docx: str | Path | None = None) -> dict:
    spec = load_spec(spec_path)
    intro_video = bool(spec.get("intro_video"))
    entries = [_entry(c["n"], c.get("title", ""), c["text"], "mp4" if (c["n"] == 0 and intro_video) else "mp3")
               for c in spec["clips"]]
    write(entries, out_dir)
    result = {"clips": len(entries), "words": sum(x["words"] for x in entries),
              "est_min": round(sum(x["est_sec"] for x in entries) / 60, 1), "docx": None}
    if docx:
        docx = Path(docx)
        if docx.exists():
            result["docx_skipped"] = f"{docx.name} уже есть (в нём могут быть правки юриста) — не перезаписан; правки забрать: voice pull"
        else:
            write_docx(entries, docx, spec.get("title", "Тексты озвучки"))
            result["docx"] = str(docx)
    return result


def write_docx(entries: list[dict], path: str | Path, title: str) -> None:
    from docx import Document
    from docx.shared import Pt
    d = Document()
    d.styles["Normal"].font.size = Pt(12)
    d.add_heading(f"ЧЕРНОВИК. {title}", level=1)
    d.add_paragraph("[для юриста: правьте текст под заголовками клипов; заголовок «NN. Название» не меняйте]")
    for en in entries:
        d.add_heading(f"{en['n']:02d}. {en['title']}", level=2)
        d.add_paragraph(en["text"])
        d.add_paragraph(f"Файл: {en['file']} · около {en['words']} слов, ~{en['est_sec']} с")
    d.save(str(path))


def read_docx(path: str | Path) -> list[tuple[int, str, str]]:
    from docx import Document
    clips: list[list] = []
    for p in Document(str(path)).paragraphs:
        t = p.text.strip()
        if not t:
            continue
        m = HEAD_RE.match(t)
        if m and p.style.name.lower().startswith("heading"):
            clips.append([int(m.group(1)), m.group(2).strip(), []])
            continue
        if clips and not SERVICE_RE.match(t):
            clips[-1][2].append(t)
    return [(n, title, " ".join(body)) for n, title, body in clips]


def pull(docx: str | Path, out_dir: str | Path) -> dict:
    """Забрать правки юриста из docx в scripts/*.txt и voiceover.json; вернуть изменённые клипы."""
    out = Path(out_dir)
    old = {x["n"]: x for x in json.loads((out / "voiceover.json").read_text(encoding="utf-8"))} \
        if (out / "voiceover.json").exists() else {}
    got = read_docx(docx)
    ns = [n for n, _, _ in got]
    if ns != list(range(len(got))):
        raise ValueError(f"в docx номера клипов идут не подряд с 00: {ns} — проверьте заголовки")
    entries = []
    for n, title, text in got:
        ext = Path(old[n]["file"]).suffix.lstrip(".") if n in old else "mp3"
        entries.append(_entry(n, title, text, ext))
    write(entries, out)
    changed = [en["n"] for en in entries if en["n"] not in old or old[en["n"]]["text_sha1"] != en["text_sha1"]]
    removed = sorted(set(old) - set(ns))
    return {"clips": len(entries), "changed": changed, "removed": removed,
            "est_min": round(sum(x["est_sec"] for x in entries) / 60, 1)}


def status(out_dir: str | Path, audio_dir: str | Path | None = None) -> dict:
    out = Path(out_dir)
    audio = Path(audio_dir) if audio_dir else out
    entries = json.loads((out / "voiceover.json").read_text(encoding="utf-8"))
    man_path = audio / "audio_manifest.json"
    manifest = {c["file"]: c.get("text_sha1") for c in
                json.loads(man_path.read_text(encoding="utf-8")).get("clips", [])} if man_path.exists() else {}
    rep = {"ok": [], "stale": [], "missing": [], "unknown": []}
    for en in entries:
        f = audio / en["file"]
        if not f.exists():
            rep["missing"].append(en["file"])
        elif en["file"] not in manifest:
            rep["unknown"].append(en["file"])
        elif manifest[en["file"]] != en["text_sha1"]:
            rep["stale"].append(en["file"])
        else:
            rep["ok"].append(en["file"])
    rep["est_min"] = round(sum(x["est_sec"] for x in entries) / 60, 1)
    return rep


CONSENT_FIELDS = ("service", "transfers", "date", "lawyer_quote")


def consent_ok(out_dir: str | Path) -> tuple[bool, str]:
    """Согласие юриста на внешний сервис озвучки / аватара: media/consent.yaml
    {service, transfers: [text, voice, face], date, lawyer_quote}."""
    p = Path(out_dir) / "consent.yaml"
    if not p.exists():
        return False, ("нет consent.yaml: внешнему исполнителю текст, голос и лицо юриста передаются только с его согласия "
                       "(service, transfers, date, lawyer_quote); если озвучивает сам юрист или локальный инструмент — --internal")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    miss = [k for k in CONSENT_FIELDS if not data.get(k)]
    return (not miss, f"consent.yaml: не заполнено {', '.join(miss)}" if miss else "ok")


def brief(out_dir: str | Path, files: list[str], deck_dir: str | Path, out_md: str | Path,
          voice_note: str = "голос, согласованный с юристом") -> Path:
    """Задание внешнему исполнителю (другой агент/человек) на озвучку и сборку видео."""
    out = Path(out_dir)
    entries = {x["file"]: x for x in json.loads((out / "voiceover.json").read_text(encoding="utf-8"))}
    todo = [entries[f] for f in files if f in entries]
    lines = [
        "# Задание: озвучка клипов и сборка видео",
        "",
        "Черновик для юриста. Ничего не публиковать и не загружать во внешние сервисы, кроме тех, на которые",
        "юрист дал согласие в текущей задаче. Колоду, PNG и тексты не менять.",
        "",
        "## 1. Озвучить клипы",
        "",
        f"Голос: {voice_note}. Текст читать дословно из файла; ударения и произношение — по словарю, если он приложен.",
        "Формат: mp3 44,1 кГц, 128–192 кбит/с, громкость около −16 LUFS.",
        "",
    ]
    lines += [f"- `{out.name}/{x['file']}` ← `scripts/{x['n']:02d}.txt` (text_sha1 `{x['text_sha1']}`)" for x in todo]
    lines += [
        "",
        "После озвучки дописать в `audio_manifest.json` (рядом с клипами) запись `{\"file\": …, \"text_sha1\": …}`",
        "для каждого клипа — хеш из списка выше. Так видно, что клип озвучен по текущему тексту.",
        "",
        "## 2. Собрать видео",
        "",
        f"Кадры — `slides/NN.png` колоды `{Path(deck_dir).name}` (пересобраны из текущей версии).",
        "Команды сборки выдаёт `python tools/business_comm/media/media.py video plan …` — выполнить их по порядку.",
        "Проверить: число кадров = числу клипов, звук на каждом сегменте, длительность итогового файла.",
    ]
    Path(out_md).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(out_md)
