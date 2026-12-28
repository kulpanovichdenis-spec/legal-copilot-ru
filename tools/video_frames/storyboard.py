"""Раскадровка видео: листы по 12 кадров с отметкой времени. Только Windows, без ffmpeg.

python -m tools.video_frames.storyboard <видео> --out <папка> [--step 0.5] [--from 13 --to 15]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

COLS, ROWS, W, H, CAPTION = 3, 4, 640, 360, 18
PER_SHEET = COLS * ROWS


def check_source(video: Path) -> Path:
    video = video.resolve()
    if "_anonymizer" in (p.lower() for p in video.parts):
        raise ValueError("Файлы из папки _anonymizer показывать модели нельзя (CLAUDE.md, «Конфиденциальность»)")
    if not video.is_file():
        raise ValueError(f"Файл не найден: {video}")
    return video


def extract(video: Path, out: Path, step: float, start: float, end: float) -> str:
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(__file__).with_name("frames.ps1")),
           "-Src", str(video), "-Out", str(out), "-Step", str(step), "-From", str(start), "-To", str(end)]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode:
        raise RuntimeError("Кадры не извлечены: " + r.stderr.decode("utf-8", "replace").strip()[:500])
    return r.stdout.decode("utf-8", "replace").strip()


def make_sheets(frames: list[Path], out: Path, name: str) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    sheets = []
    for k in range(0, len(frames), PER_SHEET):
        part = frames[k:k + PER_SHEET]
        rows = -(-len(part) // COLS)
        sheet = Image.new("RGB", (W * COLS, (H + CAPTION) * rows), "white")
        draw = ImageDraw.Draw(sheet)
        for i, f in enumerate(part):
            with Image.open(f) as src:
                im = src.convert("RGB")
            im.thumbnail((W, H))
            x, y = (i % COLS) * W, (i // COLS) * (H + CAPTION)
            sheet.paste(im, (x, y + CAPTION))
            draw.text((x + 4, y + 3), f"{float(f.stem):.2f} s", fill="black")
        path = out / f"{name}_{k // PER_SHEET + 1:02d}.jpg"
        sheet.save(path, quality=88)
        sheets.append(path)
    return sheets


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Раскадровка видео листами по 12 кадров")
    ap.add_argument("video", type=Path)
    ap.add_argument("--out", type=Path, required=True, help="папка для листов (в деле: _llm/кадры <дата>)")
    ap.add_argument("--step", type=float, default=0.5, help="шаг в секундах")
    ap.add_argument("--from", dest="start", type=float, default=0.0)
    ap.add_argument("--to", dest="end", type=float, default=0.0, help="0: до конца")
    a = ap.parse_args(argv)
    if a.step < 0.04 or a.start < 0 or (a.end and a.end <= a.start):
        ap.error("шаг не меньше 0.04; --to больше --from")
    try:
        video = check_source(a.video)
        with tempfile.TemporaryDirectory() as tmp:
            print(extract(video, Path(tmp), a.step, a.start, a.end))
            frames = sorted(Path(tmp).glob("*.jpg"))
            if not frames:
                raise RuntimeError("В заданном отрезке нет кадров")
            for p in make_sheets(frames, a.out, video.stem):
                print(p)
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
