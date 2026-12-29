"""Nepali text-to-speech. Order: Microsoft Edge neural voice (best) -> Google gTTS (fallback)."""
import asyncio
import logging
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import config

log = logging.getLogger("tts")


def clean(text: str) -> str:
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\([^)]{0,80}\)", " ", text)       # (फोटोः ...) style credits
    text = re.sub(r"[\U00010000-\U0010ffff]", " ", text)  # emoji
    text = text.replace("&", " र ").replace("​", "")
    return re.sub(r"\s+", " ", text).strip()


def duration(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return float(out.stdout.strip())


def _edge(text, path, voice, speed=1.0):
    import edge_tts
    pct = round((speed - 1.0) * 100)
    asyncio.run(edge_tts.Communicate(text, voice, rate=f"{pct:+d}%").save(str(path)))


def _gtts(text, path, speed=1.0):
    from gtts import gTTS
    gTTS(text, lang="ne").save(str(path))
    if abs(speed - 1.0) < 0.01:
        return
    path = Path(path)
    sped_up = path.with_name(f"{path.stem}.fast{path.suffix}")
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-filter:a", f"atempo={speed:.2f}",
         "-codec:a", "libmp3lame", "-q:a", "2", str(sped_up)],
        capture_output=True, text=True)
    try:
        if result.returncode:
            raise RuntimeError("could not speed up Google Nepali speech:\n" + result.stderr[-1000:])
        sped_up.replace(path)
    finally:
        if sped_up.exists():
            sped_up.unlink()


def _fake(text, path, speed=1.0):  # tests only: a soft hum whose length ~ speech length
    secs = max(1.0, len(text.split()) / (2.4 * max(0.5, speed)))
    sr = 24000
    t = np.arange(int(secs * sr)) / sr
    y = (np.sin(2 * np.pi * 180 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3.2 * t)) * 0.15 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(y.tobytes())


def synth(text: str, path, voice=None, speed: float = 1.0) -> float:
    """Write speech for `text` to `path`; return its duration in seconds."""
    text, voice = clean(text), voice or config.LONG_VOICE
    order = {"auto": ["edge", "gtts"], "edge": ["edge"], "gtts": ["gtts"], "fake": ["fake"]}[config.TTS_BACKEND]
    err = None
    for be in order:
        for attempt in range(2):
            try:
                {"edge": lambda: _edge(text, path, voice, speed),
                 "gtts": lambda: _gtts(text, path, speed),
                 "fake": lambda: _fake(text, path, speed)}[be]()
                d = duration(path)
                if d > 0.3:
                    return d
            except Exception as e:
                err = e
                log.warning("TTS %s failed (%s)", be, e)
    raise RuntimeError(f"no TTS backend worked: {err}")
