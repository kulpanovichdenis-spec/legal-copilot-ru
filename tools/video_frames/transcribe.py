"""Распознавание речи в ролике или аудиозаписи. Локально: файл в интернет не уходит.

python -m tools.video_frames.transcribe <файл> [--hint "<продукт>, гиалуронидаза"] [--out текст.md]
python -m tools.video_frames.transcribe --check
python -m tools.video_frames.transcribe --install

Программа (faster-whisper) и модель живут отдельно от проекта: ~/whisper-tools
или папка из LEGAL_COPILOT_WHISPER_DIR. Интернет нужен только для --install.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from tools.video_frames.storyboard import check_source

MODEL = "large-v3-turbo"
PACKAGE = "faster-whisper==1.2.1"

DOWNLOAD = "import sys; from faster_whisper import download_model; download_model(sys.argv[1], output_dir=sys.argv[2])"

# Звук декодируется здесь: встроенный decode_audio несовместим с новыми версиями PyAV.
WORKER = r'''
import sys
sys.stdout.reconfigure(encoding="utf-8")
import av, numpy as np
from faster_whisper import WhisperModel
model, path, lang, hint = sys.argv[1:5]
parts = []
with av.open(path) as c:
    if not c.streams.audio:
        sys.exit("В файле нет звуковой дорожки")
    r = av.AudioResampler(format="s16", layout="mono", rate=16000)
    for f in c.decode(audio=0):
        parts += [x.to_ndarray().reshape(-1) for x in r.resample(f)]
    parts += [x.to_ndarray().reshape(-1) for x in r.resample(None)]
audio = np.concatenate(parts).astype(np.float32) / 32768
m = WhisperModel(model, device="cpu", compute_type="int8", local_files_only=True)
for name, prompt in [("без подсказки", None)] + ([("с подсказкой", hint)] if hint else []):
    print(f"## Проход {name}\n")
    segments, _ = m.transcribe(audio, language=lang, beam_size=5, initial_prompt=prompt, word_timestamps=True)
    for s in segments:
        low = [w.word.strip() for w in s.words if w.probability < .6]
        print(f"- {s.start:.1f}–{s.end:.1f} с: {s.text.strip()}" + (f" (неуверенно: {', '.join(low)})" if low else ""))
    print()
'''


def home() -> Path:
    return Path(os.environ.get("LEGAL_COPILOT_WHISPER_DIR") or Path.home() / "whisper-tools")


def parts(root: Path) -> tuple[Path, Path]:
    exe = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return root / "venv" / exe, root / f"model-{MODEL}"


def missing(root: Path) -> list[str]:
    py, model = parts(root)
    out = [] if py.is_file() else ["программа"]
    if not (model / "model.bin").is_file() or not (model / "config.json").is_file():
        out.append("модель")
    return out


def install(root: Path) -> None:
    py, model = parts(root)
    if not py.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(root / "venv")], check=True)
    subprocess.run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "--timeout", "90",
                    "--retries", "8", "--only-binary", ":all:", PACKAGE], check=True)
    env = {**os.environ, "HF_HUB_DISABLE_TELEMETRY": "1", "HF_HUB_DOWNLOAD_TIMEOUT": "90"}
    subprocess.run([str(py), "-c", DOWNLOAD, MODEL, str(model)], check=True, env=env)


def transcribe(source: Path, lang: str, hint: str) -> str:
    root = home()
    if missing(root):
        raise RuntimeError(f"Распознавание речи не установлено ({', '.join(missing(root))}). Установка: SETUP.md, шаг 2б")
    py, model = parts(root)
    r = subprocess.run([str(py), "-I", "-c", WORKER, str(model), str(source), lang, hint], capture_output=True, timeout=3600)
    if r.returncode:
        raise RuntimeError("Речь не распознана: " + r.stderr.decode("utf-8", "replace").strip()[-500:])
    return (f"# Текст из файла «{source.name}»\n\nРаспознано программой, на слух не сверено.\n\n"
            + r.stdout.decode("utf-8", "replace").replace("\r\n", "\n"))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Распознавание речи на этом компьютере")
    ap.add_argument("file", type=Path, nargs="?")
    ap.add_argument("--hint", default="", help="названия и термины через запятую: второй проход для сравнения")
    ap.add_argument("--lang", default="ru")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--check", action="store_true", help="установлена ли программа")
    ap.add_argument("--install", action="store_true", help="поставить программу и модель, около 2 ГБ")
    a = ap.parse_args(argv)
    if not (a.file or a.check or a.install):
        ap.error("нужен файл, --check или --install")
    try:
        if a.install:
            install(home())
        if a.install or a.check:
            gaps = missing(home())
            print("Распознавание речи: " + ("нет: " + ", ".join(gaps) if gaps else "установлено"))
            return 1 if gaps else 0
        text = transcribe(check_source(a.file), a.lang, a.hint)
        if a.out:
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text(text, encoding="utf-8")
        print(text)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
