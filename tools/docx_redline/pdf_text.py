"""Текст PDF по страницам — для live.ps1 -PdfText (PDF, открытый у юриста).

Запуск: python tools/docx_redline/pdf_text.py <файл.pdf> [--out <файл.txt>] [--no-ocr]
Без --out текст печатается в stdout. Страницы без текстового слоя (скан) распознаются
локальным Tesseract (tools/doc_ingest/ocr_tesseract.py) и помечаются «OCR»: реквизиты,
суммы, даты, подписи и печати на них сверять с изображением страницы.
"""
import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCAN_THRESHOLD = 30  # меньше знаков на странице — считаем страницу сканом
LATIN_SHARE = 0.2  # доля латиницы, с которой страница считается двуязычной или английской
ROOT = Path(__file__).resolve().parents[2]


def latin_tokens(mixed: str) -> list[str]:
    """Латинские номера, e-mail, SWIFT из прохода rus+eng.

    Слова из букв-двойников («TOM», «HOC») и короче трёх букв («Ne» вместо «№») — искажённая кириллица, отбрасываются.
    """
    found = []
    for raw in mixed.split():
        token = raw.strip(".,;:«»\"'")
        if (len(re.findall(r"[A-Za-z]", token)) >= 3 and not re.search(r"[А-Яа-яЁё]", token)
                and re.search(r"[DFGIJLNQRSUVWZbdfghijlqrstvwz]", token) and token not in found):
            found.append(token)
    return found


def pick_ocr(rus: str, mixed: str) -> str:
    """rus портит английский текст, rus+eng — русские прописные («НДС» → «HOC»): выбор по доле латиницы."""
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", mixed)
    latin = sum(ch.isascii() for ch in letters)
    if letters and latin / len(letters) >= LATIN_SHARE:
        return mixed
    tokens = latin_tokens(mixed)
    return f"{rus.rstrip()}\n[латиница по второму проходу OCR: {'; '.join(tokens)}]" if tokens else rus


def ocr_scans(src: Path, scans: list[int]) -> tuple[dict[int, str], str]:
    """Текст страниц-сканов по номерам (с единицы) и причина, если OCR не сработал."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from tools.doc_ingest import ocr_tesseract
        only = {n - 1 for n in scans}
        with ThreadPoolExecutor(2) as pool:  # каждый проход открывает файл сам
            rus, mixed = pool.map(
                lambda lang: ocr_tesseract.ocr_pdf_pages(src, lang=lang, only=only), ("rus", "rus+eng"))
    except Exception as exc:  # noqa: BLE001 — без OCR текстовые страницы всё равно нужны
        return {}, str(exc) or type(exc).__name__
    return {n: pick_ocr(rus[n - 1], mixed[n - 1]).strip() for n in scans}, ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf")
    ap.add_argument("--out")
    ap.add_argument("--no-ocr", action="store_true", help="не распознавать страницы-сканы")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf  # старые версии PyMuPDF
        except ImportError:
            print("ERROR: не установлен PyMuPDF (пакет pymupdf)", file=sys.stderr)
            return 1
    src = Path(args.pdf)
    if not src.is_file():
        print(f"ERROR: нет файла {src}", file=sys.stderr)
        return 1
    doc = pymupdf.open(src)
    texts = [page.get_text() for page in doc]
    scans = [no for no, text in enumerate(texts, 1) if len(text.strip()) < SCAN_THRESHOLD]
    recognized, ocr_error = ({}, "")
    if scans and not args.no_ocr:
        recognized, ocr_error = ocr_scans(src, scans)
    parts, unread = [], []
    for no, text in enumerate(texts, 1):
        if no not in scans:
            parts.append(f"=== страница {no} ===\n{text}")
        elif len(recognized.get(no, "")) >= SCAN_THRESHOLD:
            parts.append(f"=== страница {no} [скан, OCR: сверить с изображением] ===\n{recognized[no]}\n")
        else:
            unread.append(no)
            rest = recognized.get(no) or text.strip()
            parts.append(f"=== страница {no} [скан: текст не прочитан] ===\n{rest}\n")
    body = "\n".join(parts)
    summary = f"Страниц: {doc.page_count}; без текстового слоя: {len(scans)}"
    if scans:
        summary += f" ({', '.join(map(str, scans))})"
        if len(scans) > len(unread):
            summary += (f"\nOCR (Tesseract): распознано {len(scans) - len(unread)}. Текст недословный: "
                        "реквизиты, суммы, даты, подписи и печати сверить с изображением страницы")
        if unread:
            summary += f"\nНе прочитаны страницы: {', '.join(map(str, unread))} — пустые либо смотреть изображение"
        if ocr_error:
            summary += f"\nOCR не сработал: {ocr_error}"
    if args.out:
        Path(args.out).write_text(body, encoding="utf-8")
        print(f"{summary}\nТекст записан: {args.out}")
    else:
        print(summary)
        print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
