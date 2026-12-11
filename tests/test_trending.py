"""Offline test: trending priority + no repeats (no network: Gemini disabled)."""
import sys, time, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config, sources, state, trending

config.GEMINI_API_KEY = ""
state._DB = Path(tempfile.mkdtemp()) / "t.db"
now = time.time()


def mk(src, title, age_h=1.0):
    return sources.Item(src, title, f"https://{src}/{abs(hash(title)) % 10**8}", now - age_h * 3600,
                        summary=title + " विस्तृत विवरण।")


ITEMS = [
    # same event, 3 outlets -> should win
    mk("Onlinekhabar", "पेट्रोल र डिजेलको मूल्य प्रतिलिटर १० रुपैयाँले बढ्यो", 1.0),
    mk("Setopati", "पेट्रोल डिजेलको मूल्य १० रुपैयाँले बढ्यो, आजैदेखि लागु", 1.5),
    mk("Ratopati", "आयल निगमले पेट्रोल डिजेलको मूल्य बढायो", 2.0),
    # politics, 2 outlets
    mk("Khabarhub", "प्रधानमन्त्रीले मन्त्रिपरिषद् विस्तार गरे, तीन नयाँ मन्त्री", 0.5),
    mk("Annapurna Post", "प्रधानमन्त्रीद्वारा मन्त्रिपरिषद् विस्तार, तीन नयाँ मन्त्री नियुक्त", 0.7),
    # routine single-outlet item
    mk("Annapurna Post", "जिल्ला समन्वय समितिको बैठक सम्पन्न", 0.2),
    # cricket, single outlet
    mk("eKantipur", "नेपाली क्रिकेट टोलीले यूएईलाई हरायो", 3.0),
]

r = trending.rank(ITEMS, "short")
top = r[0]
assert "पेट्रोल" in top.title or "मूल्य" in top.title, f"multi-outlet fuel story should win, got {top.title}"
assert len(top.outlets) == 3, top.outlets
assert r[-1].title.startswith("जिल्ला समन्वय"), "routine meeting should rank last"
print("1 ok: fuel story (3 outlets) ranked first:", top.score, "| last:", r[-1].title)

# publish the fuel story -> a re-worded version must be skipped next time, and the
# same category gets a penalty
state.record_upload("v1", top.items[0].url, "short", top.items[0].source, top.title, top.category)
again = ITEMS + [mk("Nagarik News", "पेट्रोल र डिजेलको मूल्य बढेपछि उपभोक्ता मर्कामा", 0.1)]
r2 = trending.rank(again, "short")
assert all("पेट्रोल" not in s.title for s in r2), "fuel story already published must be skipped"
assert r2[0].category != "prices"
print("2 ok: repeat skipped; next pick:", r2[0].category, "|", r2[0].title)

# publish politics -> politics gets the 'same category as last upload' penalty
p = r2[0]
state.record_upload("v2", p.items[0].url, "short", p.items[0].source, p.title, p.category)
r3 = trending.rank(ITEMS, "short")
assert all(s.category != "politics" or s.scores["penalty"] >= 30 for s in r3)
print("3 ok: after politics, next pick:", r3[0].category, "|", r3[0].title)
print("TRENDING OK")
