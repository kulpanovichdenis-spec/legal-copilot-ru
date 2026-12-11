#!/usr/bin/env python3
"""Видео из колоды: кадры static-режима (slides/NN.png) + клипы озвучки (media/NN.mp3|mp4).

plan() строит список команд ffmpeg (их можно выполнить здесь, если ffmpeg есть, или передать
исполнителю); duration() берёт длительность из самого файла — её и пишем в письмо.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PAUSE = 0.5  # секунд тишины после каждого клипа


def _q(p: Path | str) -> str:
    return str(p)


def plan(slides_dir: str | Path, media_dir: str | Path, out_mp4: str | Path, intro_layout: str = "side",
         fps: int = 25, crf: int = 23, bg: str = "#14142B") -> list[list[str]]:
    """Команды ffmpeg: сегмент на слайд + склейка. intro_layout для видео-клипа 00:
    side — слайд слева, вертикальное видео справа; full — видео на весь кадр."""
    slides_dir, media_dir, out_mp4 = Path(slides_dir), Path(media_dir), Path(out_mp4)
    pngs = sorted(slides_dir.glob("[0-9][0-9].png"))
    if not pngs:
        raise ValueError(f"нет кадров NN.png в {slides_dir}")
    work = out_mp4.parent / "_segments"
    cmds: list[list[str]] = []
    seg_files = []
    for png in pngs:
        n = png.stem
        video = media_dir / f"{n}.mp4"
        audio = media_dir / f"{n}.mp3"
        seg = work / f"{n}.mp4"
        seg_files.append(seg)
        enc = ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", str(fps),
               "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]
        if video.exists():
            if intro_layout == "side":
                fc = (f"color=c={bg}:s=1920x1080:r={fps}[bg];[0:v]scale=1460:821[sl];"
                      f"[1:v]scale=400:711:force_original_aspect_ratio=increase,crop=400:711[av];"
                      f"[bg][sl]overlay=30:130[t];[t][av]overlay=1495:185:shortest=1,format=yuv420p[v];"
                      f"[1:a]apad=pad_dur={PAUSE}[a]")
            else:
                fc = (f"[1:v]scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,"
                      f"format=yuv420p[v];[1:a]apad=pad_dur={PAUSE}[a]")
            cmds.append(["ffmpeg", "-y", "-loop", "1", "-i", _q(png), "-i", _q(video), "-filter_complex", fc,
                         "-map", "[v]", "-map", "[a]", "-shortest", *enc, _q(seg)])
        elif audio.exists():
            cmds.append(["ffmpeg", "-y", "-loop", "1", "-i", _q(png), "-i", _q(audio),
                         "-af", f"apad=pad_dur={PAUSE}", "-vf", "scale=1920:1080,format=yuv420p",
                         "-tune", "stillimage", "-shortest", *enc, _q(seg)])
        else:
            raise ValueError(f"нет клипа для кадра {png.name}: ожидался {audio.name} или {video.name}")
    listing = work / "concat.txt"
    cmds.append(["#write", _q(listing), "\n".join(f"file '{s.as_posix()}'" for s in seg_files)])
    cmds.append(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", _q(listing), "-c", "copy",
                 "-movflags", "+faststart", _q(out_mp4)])
    return cmds


def run(cmds: list[list[str]]) -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg не найден: передайте команды plan исполнителю или попросите юриста поставить ffmpeg")
    for c in cmds:
        if c[0] == "#write":
            Path(c[1]).parent.mkdir(parents=True, exist_ok=True)
            Path(c[1]).write_text(c[2] + "\n", encoding="utf-8")
            continue
        Path(c[-1]).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(c, check=True)


def duration(path: str | Path) -> float | None:
    """Длительность видео/аудио в секундах: ffprobe, иначе свойства файла Windows."""
    path = Path(path).resolve()
    if shutil.which("ffprobe"):
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True)
        try:
            return float(json.loads(r.stdout)["format"]["duration"])
        except (KeyError, ValueError, json.JSONDecodeError):
            pass
    if sys.platform == "win32":
        ps = ("$s=New-Object -ComObject Shell.Application;$f=$s.Namespace($env:BC_DIR);"
              "$i=$f.ParseName($env:BC_NAME);$i.ExtendedProperty('System.Media.Duration')")
        env = {**os.environ, "BC_DIR": str(path.parent), "BC_NAME": path.name}
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env)
        try:
            return int(r.stdout.strip()) / 1e7  # 100-нс единицы
        except ValueError:
            return None
    return None


def human(sec: float) -> str:
    m, s = divmod(round(sec), 60)
    return f"{m} мин {s:02d} с"


def about(sec: float) -> str:
    """Округлённая подпись для превью и письма: «около N минут»."""
    m = max(1, round(sec / 60))
    tail = "минуту" if m % 10 == 1 and m % 100 != 11 else ("минуты" if m % 10 in (2, 3, 4) and m % 100 not in (12, 13, 14) else "минут")
    return f"около {m} {tail}"
