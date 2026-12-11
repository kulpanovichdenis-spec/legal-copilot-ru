#!/usr/bin/env python3
"""Интерактивная HTML-колода: заготовка из content model, проверка, экспорт PDF/PNG.

Рантайм и классы — deck_shell.html; тема — theme.py. Вёрстку конкретных слайдов агент
дописывает внутри секций .slide (High freedom), проверку и экспорт делает этот модуль.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import time
from html.parser import HTMLParser
from pathlib import Path

import theme as TH

HERE = Path(__file__).parent
SHELL = HERE / "deck_shell.html"
DRAFT = "ЧЕРНОВИК"
MARKER_RE = re.compile(r"\[(ПРОВЕРИТЬ|СВЕРИТЬ|УКАЗАТЬ|СТРАТЕГИЧЕСКОЕ РЕШЕНИЕ|ВОПРОС БИЗНЕСУ|ИНСТРУМЕНТ НЕДОСТУПЕН)[^\]]*\]")
FINAL_RE = re.compile(r"(финальн|готов[аоы]?\s+к\s+(показу|отправке|подаче|рассылке))", re.IGNORECASE)
DEBRIS_RE = re.compile(r"(lorem ipsum|click to add|\bTODO\b|\bTBD\b|placeholder)", re.IGNORECASE)
EXTERNAL_RE = re.compile(r"(<link\b[^>]*href=\"https?:|<script[^>]+src=\"https?:|src=\"https?:|url\(\s*['\"]?https?:|@import)", re.IGNORECASE)
ASSET_RE = re.compile(r"""(?:src|href)="([^"#:?]+\.(?:png|jpe?g|gif|svg|webp|mp4|mp3|webm))\"""", re.IGNORECASE)


def e(text) -> str:
    return html.escape(str(text or ""), quote=True)


# ---------- заготовка ----------

def _item_text(item: dict) -> str:
    for k in ("text", "what", "label", "title", "q", "message"):
        if item.get(k):
            return str(item[k])
    return ""


def _clip(n: int, clips: str | None, intro_video: bool) -> str:
    if not clips:
        return ""
    ext = "mp4" if (n == 0 and intro_video) else "mp3"
    return f' data-clip="{e(clips.rstrip("/"))}/{n:02d}.{ext}"'


def _chrome(n: int, total: int, logo_html: str, draft: bool) -> str:
    out = '<div class="band"></div>' + logo_html
    if draft:
        out += f'<div class="draft">{DRAFT}</div>'
    if n:
        out += f'<div class="num">{n} / {total - 1}</div>'
    return out


def scaffold(model: dict, theme: dict, clips: str | None = None, intro_video: bool = False,
             logo_src: str | None = None) -> str:
    import bc_model as M
    idx = M.index_items(model)
    story = M.main_storyline(model)
    total = len(story) + 1
    logo_html = f'<img class="logo" src="{e(logo_src)}" alt="">' if logo_src else ""
    p = model["project"]
    sections = [
        f'<section class="slide" data-notes="{e(model["minto"].get("answer", ""))}"{_clip(0, clips, intro_video)}>\n'
        f'  <div class="t-title in" style="--d:.1s">{e(p["title"])}</div>\n'
        f'  <div class="t-line grow" style="--d:.5s"></div>\n'
        f'  <div class="t-sub in" style="--d:.8s">{e(model["minto"].get("answer", ""))}</div>\n'
        f'  {_chrome(0, total, logo_html, True)}\n</section>'
    ]
    for n, s in enumerate(story, start=1):
        refs = [idx[r] for r in s.get("evidence_refs", []) if r in idx]
        lead = _item_text(refs[0]) if refs else ""
        cards = "".join(
            f'<div class="card in" style="--d:{0.6 + 0.2 * k:.1f}s"><div class="what">{e(_item_text(it))}</div></div>'
            for k, it in enumerate(refs[1:4]))
        src_ids = sorted({sid for it in refs for sid in it.get("source_refs", [])})
        src_titles = [x.get("title") or x.get("id") for x in model.get("sources", []) if x.get("id") in src_ids]
        notes = " ".join(filter(None, [s.get("talk_track", ""), ("Источники: " + "; ".join(src_titles)) if src_titles else ""]))
        sections.append(
            f'<section class="slide" data-notes="{e(notes)}"{_clip(n, clips, intro_video)}>\n'
            f'  <div class="h in">{e(s.get("message", ""))}</div>\n'
            f'  <div class="h-line grow" style="--d:.3s"></div>\n'
            f'  <div class="body">' + (f'<div class="lead in" style="--d:.4s">{e(lead)}</div>' if lead else "")
            + (f'<div class="cards">{cards}</div>' if cards else "") + '</div>\n'
            f'  {_chrome(n, total, logo_html, True)}\n</section>')
    return build(p["title"], theme, "\n\n".join(sections))


def build(title: str, theme: dict, slides_html: str, deck_css: str = "") -> str:
    shell = SHELL.read_text(encoding="utf-8")
    return (shell.replace("{{TITLE}}", e(title)).replace("{{THEME_CSS}}", TH.css_vars(theme))
            .replace("{{DECK_CSS}}", deck_css).replace("{{SLIDES}}", slides_html))


# ---------- разбор и проверка ----------

class _Deck(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.slides: list[dict] = []
        self._depth = 0          # глубина внутри текущей секции
        self._skip = 0           # внутри script/style
        self.text_outside: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "section" and "slide" in (a.get("class") or "").split() and not self._depth:
            self.slides.append({"notes": a.get("data-notes"), "clip": a.get("data-clip"), "text": []})
            self._depth = 1
            return
        if self._depth and tag not in ("br", "img", "hr", "input", "meta", "source"):
            self._depth += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if self._depth and tag not in ("br", "img", "hr", "input", "meta", "source"):
            self._depth -= 1

    def handle_data(self, data):
        if self._skip:
            return
        if self._depth and self.slides:
            self.slides[-1]["text"].append(data)


def parse(path: str | Path) -> list[dict]:
    p = _Deck()
    p.feed(Path(path).read_text(encoding="utf-8"))
    for s in p.slides:
        s["text"] = re.sub(r"\s+", " ", " ".join(s["text"])).strip()
    return p.slides


def decision_recorded(ref: str | None) -> bool:
    """--decision-ref «<файл>::<цитата>»: решение юриста записано в файле дела (обычно case-context.md)."""
    if not ref or "::" not in ref:
        return False
    file, quote = ref.split("::", 1)
    p = Path(file)
    return bool(quote.strip()) and p.is_file() and quote.strip() in p.read_text(encoding="utf-8")


def check(path: str | Path, decision_ref: str | None = None, business: bool = False) -> list[tuple[str, str, str]]:
    """Возвращает [(уровень, код, сообщение)]; уровень error блокирует экспорт и раздачу.
    decision_ref — запись решения юриста о снятии метки черновика; business — проверка раздаваемой копии."""
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    slides = parse(path)
    issues: list[tuple[str, str, str]] = []
    if not slides:
        return [("error", "D00", "нет секций <section class=\"slide\">")]
    if not any(DRAFT in s["text"] for s in slides):
        if decision_ref and not decision_recorded(decision_ref):
            issues.append(("error", "D01", f"решение о снятии метки не найдено по ссылке {decision_ref!r} (нужно «<файл>::<цитата из записи>»)"))
        elif not decision_ref:
            issues.append(("error", "D01", f"нет метки «{DRAFT}» на слайдах; снимать её можно только по решению юриста, записанному в деле (--decision-ref «case-context.md::<цитата>»)"))
    if business and (any((s["notes"] or "").strip() for s in slides) or 'id="notes"' in raw):
        issues.append(("error", "D08", "в раздаваемой копии остались заметки докладчика (нормы, статусы, маркеры) — сделать deck business-copy"))
    for m in EXTERNAL_RE.finditer(raw):
        issues.append(("error", "D02", f"внешний ресурс: {m.group(0)[:80]} — колода должна быть самодостаточной"))
    for n, s in enumerate(slides):
        if not business and not (s["notes"] or "").strip():
            issues.append(("warn", "D03", f"слайд {n}: нет data-notes (заметки докладчика: источники, статусы, нормы)"))
        if FINAL_RE.search(s["text"]):
            issues.append(("error", "D04", f"слайд {n}: формулировка «финальный / готов к …»"))
        if DEBRIS_RE.search(s["text"]):
            issues.append(("error", "D04", f"слайд {n}: мусор заготовки"))
        for m in MARKER_RE.finditer(s["text"]):
            issues.append(("error", "D05", f"слайд {n}: служебный маркер {m.group(0)} на слайде — перенести в data-notes, на слайде дать понятную формулировку"))
    for m in ASSET_RE.finditer(raw):
        if not (path.parent / m.group(1)).exists() and "{{" not in m.group(1):
            issues.append(("error", "D07", f"нет файла {m.group(1)}"))
    clips = [s["clip"] for s in slides if s["clip"]]
    if clips and len(clips) != len(slides):
        issues.append(("warn", "D06", f"клипы есть у {len(clips)} из {len(slides)} слайдов; без клипа слайд в автопоказе держится data-sec"))
    for n, s in enumerate(slides):
        if s["clip"] and not (path.parent / s["clip"]).exists():
            issues.append(("warn", "D06", f"слайд {n}: клип {s['clip']} ещё не создан"))
    return issues


NOTES_ATTR_RE = re.compile(r'\sdata-notes="[^"]*"')


def business_copy(src: str | Path, out: str | Path) -> Path:
    """Копия для раздачи бизнесу: без заметок докладчика (нормы, статусы, маркеры, источники)
    и без панели заметок. Копия с заметками остаётся у юриста в папке дела."""
    raw = Path(src).read_text(encoding="utf-8")
    raw = NOTES_ATTR_RE.sub("", raw)
    raw = re.sub(r'<div id="notes"></div>', "", raw)
    raw = raw.replace(" · N — заметки докладчика", "")
    Path(out).write_text(raw, encoding="utf-8")
    return Path(out)


# ---------- экспорт ----------

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def find_browser() -> str | None:
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return next((b for b in BROWSERS if Path(b).exists()), None)


def export_pdf(deck: str | Path, pdf: str | Path, timeout: int = 120) -> Path:
    browser = find_browser()
    if not browser:
        raise RuntimeError("не найден Edge/Chrome для печати в PDF")
    deck, pdf = Path(deck).resolve(), Path(pdf).resolve()
    before = pdf.stat().st_mtime if pdf.exists() else 0
    url = deck.as_uri() + "?static=1"
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--virtual-time-budget=4000", f"--print-to-pdf={pdf}", url],
                   check=False, timeout=timeout, capture_output=True)
    t0 = time.time()
    while time.time() - t0 < 15 and not (pdf.exists() and pdf.stat().st_mtime > before):
        time.sleep(0.5)
    if not (pdf.exists() and pdf.stat().st_mtime > before):
        raise RuntimeError(f"PDF не создан: {pdf}")
    return pdf


def export_png(pdf: str | Path, out_dir: str | Path, width: int = 1920) -> list[Path]:
    import fitz  # PyMuPDF
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    with fitz.open(str(pdf)) as doc:
        for n, page in enumerate(doc):
            zoom = width / page.rect.width
            out = out_dir / f"{n:02d}.png"
            page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).save(str(out))
            files.append(out)
    return files
