"""Trending priority: rank fetched news by how likely it is to trend in Nepal right now.

1. Cluster articles about the same event across outlets (multi-outlet coverage is
   the strongest "this is trending" signal).
2. Score each story 0-100 from:
     coverage  - how many outlets carry it
     recency   - exponential decay, half-life ~4 h
     interest  - keyword categories Nepali audiences react to (prices, disasters,
                 cricket, government, exams, remittance ...)
     llm       - Gemini rates trending potential in Nepal's current situation
                 (structured JSON output; skipped gracefully without a key)
3. Anti-repetition against what this channel already published:
     * similar to an upload in the last REPEAT_WINDOW_H hours  -> skipped
     * Gemini says "same topic as a recent upload"             -> big penalty
     * same category as the last upload / last 3 uploads       -> penalty
     * outlet used a lot in the last 24 h                      -> small penalty
The ranked list is logged and saved to data/trending_last.json so you can see why
a story won.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import dataclass, field

from . import config, state

log = logging.getLogger("trending")

REPEAT_WINDOW_H = float(__import__("os").environ.get("TREND_REPEAT_WINDOW_H", 72))
LLM_MAX_STORIES = 30

# category -> (base interest 0-100, keywords in Nepali/English)
CATEGORIES: dict[str, tuple[int, list[str]]] = {
    "disaster": (95, ["भूकम्प", "बाढी", "पहिरो", "आगलागी", "डुबान", "दुर्घटना", "हिमपहिरो", "चट्याङ", "earthquake",
                      "flood", "landslide", "fire", "accident", "crash", "विमान दुर्घटना", "बस दुर्घटना", "मृत्यु"]),
    "prices": (90, ["पेट्रोल", "डिजेल", "इन्धन", "ग्यास", "सुनको मूल्य", "सुन", "चाँदी", "मूल्यवृद्धि", "महँगी", "भाडा",
                    "fuel price", "petrol", "gold price", "inflation", "विद्युत महसुल", "लोडसेडिङ"]),
    "politics": (85, ["प्रधानमन्त्री", "सरकार", "संसद", "मन्त्री", "राष्ट्रपति", "निर्वाचन", "चुनाव", "गठबन्धन", "राजीनामा",
                      "अविश्वास", "दल", "ओली", "प्रचण्ड", "देउवा", "बालेन", "रवि लामिछाने", "prime minister", "election",
                      "parliament", "minister", "resign", "coalition", "आन्दोलन", "प्रदर्शन", "जेनजी", "gen z", "protest"]),
    "crime": (80, ["पक्राउ", "हत्या", "बलात्कार", "ठगी", "भ्रष्टाचार", "घुस", "अख्तियार", "तस्करी", "लागुऔषध", "गिरफ्तार",
                   "arrest", "murder", "corruption", "scam", "fraud", "bribe", "smuggling"]),
    "sports": (80, ["क्रिकेट", "फुटबल", "विश्वकप", "राष्ट्रिय टोली", "रोहित पौडेल", "सन्दीप लामिछाने", "दीपेन्द्र",
                    "एनपीएल", "cricket", "football", "world cup", "npl", "nepal team", "medal", "पदक"]),
    "jobs_abroad": (78, ["वैदेशिक रोजगार", "रेमिट्यान्स", "विप्रेषण", "कतार", "मलेसिया", "युएई", "साउदी", "कोरिया", "जापान",
                         "अमेरिका भिसा", "भिसा", "remittance", "foreign employment", "visa", "migrant", "ईपीएस"]),
    "education": (70, ["एसईई", "परीक्षा", "नतिजा", "भर्ना", "छात्रवृत्ति", "विश्वविद्यालय", "लोकसेवा", "see result", "exam",
                       "result", "scholarship", "loksewa"]),
    "weather": (68, ["मौसम", "वर्षा", "हिमपात", "चिसो", "शीतलहर", "गर्मी", "मनसुन", "weather", "rain", "snow", "cold wave",
                     "monsoon", "हुस्सु", "कुहिरो"]),
    "health": (66, ["डेंगु", "महामारी", "अस्पताल", "रोग", "भाइरस", "खोप", "dengue", "virus", "outbreak", "hospital", "vaccine"]),
    "international": (60, ["भारत", "चीन", "अमेरिका", "सीमा", "युद्ध", "india", "china", "usa", "border", "war", "un "]),
    "economy": (60, ["बजेट", "राष्ट्र बैंक", "ब्याजदर", "सेयर", "नेप्से", "कर", "ऋण", "budget", "nepse", "share market",
                     "interest rate", "tax", "loan"]),
    "infrastructure": (55, ["सडक", "पुल", "विमानस्थल", "उडान", "मेलम्ची", "जलविद्युत", "highway", "airport", "flight", "bridge",
                            "hydropower"]),
    "entertainment": (55, ["फिल्म", "गायक", "कलाकार", "चलचित्र", "भाइरल", "टिकटक", "film", "singer", "actor", "viral", "tiktok"]),
    "society": (45, []),
    # routine official news rarely trends
    "routine": (20, ["बैठक", "सम्पन्न", "कार्यक्रम", "उद्घाटन", "शुभकामना", "गोष्ठी", "अभिमुखीकरण", "अन्तरक्रिया",
                     "ज्ञापनपत्र", "भेटवार्ता", "सम्मान", "शिलान्यास", "प्रशिक्षण", "अनुगमन", "निर्देशन", "meeting",
                     "seminar", "inaugurat", "workshop", "felicitat"]),
}
CATEGORY_NAMES = list(CATEGORIES)

_STOP = set("र यो त्यो मा को का की ले लाई बाट पनि छ छन् हो थियो गरे गर्ने भने तर वा एक यस उस नै हुन हुने भएको गरेको "
            "गर्न दिए दिएको सम्म अनुसार लागि बारे गर्दै गरी भए भन्ने आज नयाँ".split())


def _toks(title: str) -> set:
    return {t for t in state.tokens(title) if t not in _STOP and len(t) > 1}


def same_story(a: str, b: str) -> bool:
    """Looser than state.similar: different outlets word the same event differently."""
    x, y = _toks(a), _toks(b)
    if not x or not y:
        return False
    inter = len(x & y)
    return inter >= 2 and inter / min(len(x), len(y)) >= 0.4


@dataclass
class Story:
    items: list
    title: str
    outlets: set = field(default_factory=set)
    published: float = 0.0
    category: str = "society"
    scores: dict = field(default_factory=dict)
    score: float = 0.0
    note: str = ""

    def as_log(self):
        s = self.scores
        return (f"{self.score:5.1f} | cov {s.get('coverage', 0):3.0f} rec {s.get('recency', 0):3.0f} "
                f"int {s.get('interest', 0):3.0f} llm {s.get('llm', '-')!s:>3} pen {s.get('penalty', 0):4.0f} "
                f"| {self.category:<13} | {len(self.outlets)} outlet(s) | {self.title[:70]} {self.note}")


def cluster(items) -> list[Story]:
    stories: list[Story] = []
    for it in sorted(items, key=lambda i: -i.published):
        for st in stories:
            if same_story(it.title, st.title):
                st.items.append(it)
                st.outlets.add(it.source)
                st.published = max(st.published, it.published)
                break
        else:
            stories.append(Story([it], it.title, {it.source}, it.published))
    return stories


def categorize(text: str) -> tuple[str, int]:
    low = text.lower()
    best, best_hits = "society", 0
    for cat, (_, kws) in CATEGORIES.items():
        hits = sum(1 for k in kws if k.lower() in low)
        if hits > best_hits:
            best, best_hits = cat, hits
    base = CATEGORIES[best][0]
    return best, min(100, base + 5 * max(0, best_hits - 1))


def _heuristic(st: Story, now: float):
    n = len(st.outlets)
    coverage = {1: 0, 2: 45, 3: 70, 4: 85}.get(n, 100)
    age_h = max(0.0, (now - st.published) / 3600)
    recency = 100 * math.exp(-age_h / 5.8)  # ~4 h half-life
    text = " ".join(i.title + " " + (i.summary or "")[:200] for i in st.items[:3])
    st.category, interest = categorize(text)
    st.scores.update(coverage=coverage, recency=round(recency), interest=interest)
    return 0.40 * coverage + 0.25 * recency + 0.35 * interest


LLM_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "stories": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "id": {"type": "INTEGER"},
                    "score": {"type": "INTEGER", "description": "0-100 trending potential in Nepal right now"},
                    "category": {"type": "STRING", "enum": CATEGORY_NAMES},
                    "same_as_recent": {"type": "BOOLEAN",
                                       "description": "true if it is the same topic/event as a recently published video"},
                },
                "required": ["id", "score", "category", "same_as_recent"],
            },
        }
    },
    "required": ["stories"],
}


def _llm_scores(stories: list[Story], recent_titles: list[str]) -> dict:
    if not config.GEMINI_API_KEY or not stories:
        return {}
    import requests
    lines = "\n".join(f"{i}. [{len(s.outlets)} outlets, {max(0, (time.time() - s.published) / 3600):.1f}h old] {s.title}"
                      for i, s in enumerate(stories))
    recent = "\n".join(f"- {t}" for t in recent_titles[:15]) or "- (none)"
    prompt = f"""You are the editor of a fast-growing Nepali news YouTube Shorts channel.
Rate how likely each story below is to TREND and get views in Nepal right now, given the
current situation in Nepal. High scores for: nationwide impact, things people talk about and share
(prices, disasters, major political moves, scandals, big sports results, exams, jobs abroad),
breaking developments, strong emotion or controversy. Low scores for routine announcements,
local meetings, ceremonies, press releases, opinion pieces and minor updates.

Also mark same_as_recent=true when a story is the same topic/event (even if worded differently)
as one of the channel's recently published videos - viewers don't want repeats.

Recently published videos:
{recent}

Stories (id. [coverage, age] headline):
{lines}

Return JSON with one entry per story id: score 0-100, category, same_as_recent."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                                 "responseSchema": LLM_SCHEMA}}
    for model in config.GEMINI_MODELS:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": config.GEMINI_API_KEY}, json=body, timeout=60)
            r.raise_for_status()
            raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
            out = {}
            for e in data.get("stories", []):
                i = int(e.get("id", -1))
                if 0 <= i < len(stories):
                    out[i] = (max(0, min(100, int(e.get("score", 0)))), e.get("category") or "",
                              bool(e.get("same_as_recent")))
            log.info("trending: Gemini (%s) scored %d stories", model, len(out))
            return out
        except Exception as e:
            log.warning("trending: Gemini %s failed: %s", model, e)
    return {}


def rank(items, kind: str = "short", use_llm: bool = True) -> list[Story]:
    """Return stories best-first. Each story's .items are ordered least-used outlet first."""
    now = time.time()
    recent = state.recent_uploads(REPEAT_WINDOW_H, kind)
    recent_titles = [r["title"] for r in recent if r["title"]]
    recent_cats = [r["category"] for r in recent if r["category"]]
    usage = state.source_usage(24, kind)

    stories = []
    for st in cluster(items):
        if any(same_story(st.title, t) or state.similar(st.title, t) for t in recent_titles):
            log.info("trending: skip (already covered recently): %s", st.title[:70])
            continue
        st.score = _heuristic(st, now)
        stories.append(st)
    stories.sort(key=lambda s: -s.score)

    llm = _llm_scores(stories[:LLM_MAX_STORIES], recent_titles) if use_llm else {}
    for i, st in enumerate(stories):
        pen = 0.0
        if i in llm:
            score, cat, same = llm[i]
            st.scores["llm"] = score
            if cat in CATEGORIES:
                st.category = cat
            st.score = 0.5 * score + 0.5 * st.score
            if same:
                pen += 50
                st.note = "(same topic as a recent video)"
        if recent_cats:
            if st.category == recent_cats[0]:
                pen += 30
            elif st.category in recent_cats[:3]:
                pen += 15
        pen += min(12, 3 * min(usage.get(o, (0, 0))[0] for o in st.outlets))
        st.scores["penalty"] = pen
        st.score = round(st.score - pen, 1)
        st.items.sort(key=lambda it: (usage.get(it.source, (0, 0))[0], -len(it.summary or ""), -it.published))
    stories.sort(key=lambda s: -s.score)

    log.info("trending ranking (%s), top %d of %d stories:", kind, min(8, len(stories)), len(stories))
    for st in stories[:8]:
        log.info("  %s", st.as_log())
    try:
        (config.DATA_DIR / "trending_last.json").write_text(json.dumps(
            [{"score": s.score, "category": s.category, "outlets": sorted(s.outlets), "title": s.title,
              "scores": s.scores, "note": s.note} for s in stories[:30]], ensure_ascii=False, indent=1),
            encoding="utf-8")
    except Exception:
        pass
    return stories
