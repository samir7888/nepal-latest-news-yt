"""Background music. Drop your own royalty-free .mp3/.wav/.m4a files into assets/music/ and
one is picked at random per video. If the folder is empty a simple synthetic
news-bed is generated once so the pipeline always has music."""
import random
import wave

import numpy as np

from . import config

DIR = config.ASSETS / "music"
EXT = (".mp3", ".wav", ".m4a", ".ogg", ".aac")


def _synth(path, seconds=60, sr=44100, bpm=104):
    beat = 60 / bpm
    n = int(seconds * sr)
    t = np.arange(n) / sr
    out = np.zeros(n)
    notes = {"A": 55.0, "F": 43.65, "C": 65.41, "G": 49.0}
    chords = [("A", [220, 261.6, 329.6]), ("F", [174.6, 220, 261.6]),
              ("C", [261.6, 329.6, 392]), ("G", [196, 246.9, 293.7])]
    bar = beat * 4
    for i in range(int(seconds / bar) + 1):
        root, ch = chords[i % 4]
        s, e = int(i * bar * sr), min(n, int((i + 1) * bar * sr))
        if s >= n:
            break
        tt = t[s:e] - t[s]
        env = np.minimum(1, tt / 0.4) * np.minimum(1, (bar - tt) / 0.4)
        out[s:e] += sum(np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(4 * np.pi * f * tt) for f in ch) * env * 0.05
        for k in range(8):  # driving eighth-note bass
            bs = s + int(k * beat / 2 * sr)
            be = min(e, bs + int(beat / 2 * sr * 0.9))
            if bs >= be:
                continue
            bt = np.arange(be - bs) / sr
            out[bs:be] += np.sin(2 * np.pi * notes[root] * bt) * np.exp(-bt * 7) * 0.45
    for k in range(int(seconds / beat)):  # hi-hat + kick
        hs = int(k * beat * sr)
        he = min(n, hs + int(0.05 * sr))
        out[hs:he] += np.random.default_rng(k).normal(0, 0.05, he - hs) * np.linspace(1, 0, he - hs)
        ke = min(n, hs + int(0.18 * sr))
        kt = np.arange(ke - hs) / sr
        out[hs:ke] += np.sin(2 * np.pi * (110 * np.exp(-kt * 14) + 40) * kt) * np.exp(-kt * 12) * 0.5
    out = np.tanh(out * 1.4)
    out /= np.abs(out).max()
    pcm = (out * 0.8 * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def pick() -> str:
    DIR.mkdir(parents=True, exist_ok=True)
    files = [p for p in DIR.iterdir() if p.suffix.lower() in EXT and not p.name.startswith("_")]
    if files:
        return str(random.choice(files))
    p = DIR / "_generated_news_bed.wav"
    if not p.exists():
        _synth(p)
    return str(p)


def sting(seconds=5.0, sr=44100) -> str:
    """Broadcast-style opening/closing sting: rising sweep, impact, bright 4-note motif."""
    path = config.ASSETS / "_sting.wav"
    if path.exists():
        return str(path)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    out = np.zeros(n)
    sweep_end = 1.1
    m = t < sweep_end
    f = 150 * (1 + 7 * (t[m] / sweep_end) ** 2)
    out[m] += np.sin(2 * np.pi * np.cumsum(f) / sr) * (t[m] / sweep_end) * 0.35
    out[m] += np.random.default_rng(1).normal(0, 0.2, m.sum()) * (t[m] / sweep_end) ** 3
    i0 = int(sweep_end * sr)
    tt = t[: n - i0]
    out[i0:] += np.sin(2 * np.pi * (70 * np.exp(-tt * 3) + 38) * tt) * np.exp(-tt * 2.2) * 0.9      # impact
    for k, fr in enumerate([523.25, 659.25, 783.99, 1046.5]):                                    # motif
        s0 = int((sweep_end + 0.15 + k * 0.28) * sr)
        if s0 >= n:
            break
        mt = np.arange(n - s0) / sr
        env = np.exp(-mt * 2.4) * np.minimum(1, mt / 0.01)
        out[s0:] += (np.sin(2 * np.pi * fr * mt) + 0.35 * np.sin(4 * np.pi * fr * mt)) * env * 0.22
    out *= np.minimum(1, (seconds - t) / 0.8)
    out = np.tanh(out * 1.2)
    out /= np.abs(out).max()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((out * 0.85 * 32767).astype("<i2").tobytes())
    return str(path)
