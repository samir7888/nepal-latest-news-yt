"""Offline end-to-end test: mocked news feed, real render, dedupe + 2-day TTL, no upload."""
import os, sys, time, tempfile, io
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image
import main
from src import config, sources, state, seo, tts

config.TTS_BACKEND = "fake"
_tts_calls = []
_orig_synth = tts.synth
def _spy_synth(text, path, voice=None, speed=1.0):
    _tts_calls.append((text, voice, speed))
    return _orig_synth(text, path, voice=voice, speed=speed)
tts.synth = _spy_synth

state._DB = Path(tempfile.mkdtemp()) / "t.db"
now = time.time()
def mk(src, title, url, age_h=1):
    return sources.Item(src, title, url, now - age_h * 3600,
        summary="सरकारले आज नयाँ निर्णय गर्दै काठमाडौंमा पत्रकार सम्मेलन गरेको छ। निर्णयले सर्वसाधारणलाई राहत मिल्ने अपेक्षा गरिएको छ।",
        image_urls=["a", "b"])
ITEMS = [mk("A", "सरकारले नयाँ बजेट सार्वजनिक गर्‍यो आज काठमाडौंमा", "https://a/1"),
         mk("B", "सरकारले नयाँ बजेट सार्वजनिक गर्‍यो आज काठमाडौंमा भन्दै", "https://b/9"),  # same story
         mk("C", "त्रिभुवन विमानस्थलमा उडान ढिलाइ यात्रु मर्कामा", "https://c/2")]
sources.fetch_latest = lambda: list(ITEMS)
sources.enrich = lambda i: i
sources.download_images = lambda i: [Image.new("RGB", (1200, 800), (40, 90, 160)), Image.new("RGB", (900, 900), (160, 60, 60))]
config.OUTPUT_DIR = Path(tempfile.mkdtemp())
main.config.OUTPUT_DIR = config.OUTPUT_DIR

import src.uploader as up
n = {"c": 0}
def fake_upload(p, meta, kind="short"): n["c"] += 1; return f"vid{n['c']}"
up.upload = fake_upload
config.MAX_UPLOADS_PER_DAY = 99

r1 = main.cycle(); r2 = main.cycle(); r3 = main.cycle()
print("results:", r1, r2, r3)
assert (r1, r2) == ("vid1", "vid2"), "two distinct stories should publish"
assert r3 is None, "duplicate-outlet story + used stories must be skipped"
# TTL: pretend everything was used 3 days ago -> purged -> publishable again
import sqlite3
# (uploads age too: the trending repeat-guard looks back 72 h at published videos)
c = sqlite3.connect(state._DB); c.execute("UPDATE seen SET ts = ts - 4*86400"); c.execute("UPDATE uploads SET ts = ts - 4*86400"); c.commit(); c.close()
assert main.cycle() == "vid3", "after 2-day TTL stories become eligible again"
assert state.uploads_last_24h() == 1
assert _tts_calls and all(spd == 1.2 and v == config.TTS_VOICE for _, v, spd in _tts_calls)
assert all(it.title not in txt for it in ITEMS for txt, _, _ in _tts_calls), "only white-card summary should be spoken"
print("ALL OK;", len(list(config.OUTPUT_DIR.glob("*.mp4"))), "videos rendered")
