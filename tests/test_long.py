"""Offline tests: scheduler slots, per-kind dedupe, and the full long-form run() with mocked news."""
import datetime as dt, sys, tempfile, time
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image
import main
from src import config, longform, sources, state

if __name__ == "__main__":
    # --- scheduler: Nepal-time slots
    tz = ZoneInfo(config.TZ)
    def nxt(h, m):
        return [(a.strftime("%H:%M"), k) for a, k in main._slots(dt.datetime(2026, 12, 11, h, m, tzinfo=tz))[:3]]
    assert nxt(6, 59) == [("07:00", "short"), ("08:00", "long"), ("11:00", "short")], nxt(6, 59)
    assert nxt(20, 1) == [("22:00", "short"), ("07:00", "short"), ("08:00", "long")], nxt(20, 1)
    assert nxt(23, 30)[0] == ("07:00", "short")
    print("schedule ok")

    # --- state: kinds are independent, TTL shared
    state._DB = Path(tempfile.mkdtemp()) / "t.db"
    state.mark_seen("https://a/1", "सरकारले नयाँ बजेट सार्वजनिक गर्‍यो आज", "short")
    assert state.is_seen("https://a/1", "x", "short") and not state.is_seen("https://a/1", "x", "long")
    print("kinds ok")

    # --- long run() with mocked network + fake voice
    config.TTS_BACKEND = "fake"
    config.OUTPUT_DIR = Path(tempfile.mkdtemp()); longform.config.OUTPUT_DIR = config.OUTPUT_DIR
    now = time.time()
    def mk(src, title, url, i):
        it = sources.Item(src, title, url, now - 3600, summary="सरकारले आज नयाँ निर्णय गरेको छ। निर्णयले सर्वसाधारणलाई राहत मिल्ने अपेक्षा गरिएको छ। यसबारे थप छलफल हुने जनाइएको छ।")
        return it
    TITLES = [
        "सरकारले नयाँ बजेट सार्वजनिक गर्‍यो काठमाडौंमा",
        "त्रिभुवन विमानस्थलमा कुहिरोले उडान ढिलाइ भयो आज",
        "प्रहरीले ठूलो रकम बरामद गर्‍यो वीरगन्जमा",
        "विद्युत् महसुल घटाउने निर्णय मन्त्रिपरिषद्ले गर्‍यो",
        "नेपाल क्रिकेट टोली विजयी भयो आज खेलमा",
        "सुनको मूल्य आज फेरि बढ्यो बजारमा",
        "पेट्रोलियम पदार्थको मूल्य समायोजन गर्ने निर्णय",
        "काठमाडौं उपत्यकामा मेलम्चीको पानी वितरण सुरु",
        "स्वास्थ्य मन्त्रालयले निःशुल्क खोप अभियान चलाउने",
        "किसानलाई रासायनिक मल वितरण सुरु भएको घोषणा",
        "संसदको आगामी अधिवेशन अर्को साताबाट सुरु हुने",
        "राष्ट्र बैंकले नयाँ मौद्रिक नीति समीक्षा सार्वजनिक गर्‍यो",
    ]
    ITEMS = [mk(f"Src{i%3}", t, f"https://s/{i}", i) for i, t in enumerate(TITLES)]
    ITEMS.append(mk("NoImg", "तस्बिर नभएको समाचार यहाँ छ आज", "https://noimg/1", 99))
    ITEMS.append(mk("Dup", TITLES[0] + " भन्दै", "https://dup/9", 9))   # same story, other outlet
    sources.fetch_latest = lambda: list(ITEMS)
    sources.enrich = lambda i: i
    sources.download_images = lambda i, **k: [] if i.source == "NoImg" else [
        Image.new("RGB", (1600, 1000), (30 + 20 * len(i.title) % 120, 80, 150)),
        Image.new("RGB", (900, 1100), (150, 70, 70)),
    ]
    import src.uploader as up
    calls = []
    up.upload = lambda p, meta, kind="short": (calls.append((kind, meta)), "vidL")[1] and "vidL"
    up.set_thumbnail = lambda v, p: calls.append(("thumb", p))
    config.MAX_UPLOADS_PER_DAY = 99

    vid = longform.run()
    assert vid == "vidL"
    kind, meta = calls[0]
    from src import longscript
    assert kind == "long" and len(meta["title"]) <= 100 and "0:00" in meta["description"] and len(meta["tags"]) > 5
    assert "Today news 🔴 nepali news" in meta["title"] and longscript.today_bs_en() in meta["title"]
    assert "aaja ka mukhya samachar" in meta["description"] and "mukhya samachar nepali," in meta["description"]
    print("TITLE:", meta["title"]); print(meta["description"][:600])
    thumbs = [c[1] for c in calls if c[0] == "thumb"]
    assert thumbs and Image.open(thumbs[0]).size == (1280, 720)
    used = [t for t in TITLES if state.is_seen("x", t, "long")]
    assert len(used) >= 10, f"expected >= 10 stories, got {len(used)}"
    assert not state.is_seen("https://noimg/1", "तस्बिर नभएको समाचार यहाँ छ आज", "long")
    assert not state.is_seen("https://dup/9", "z", "short")
    assert longform.run() in (None, "vidL")  # second run uses remaining stories or skips; never repeats
    assert state.uploads_last_24h() >= 1
    d = longform.run(dry_run=True)
    print("LONG OK", len(used), "stories marked;", d)
