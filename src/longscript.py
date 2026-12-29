"""Anchor script for the long bulletin: per-story headline + spoken narration, plus SEO extras.

Gemini (free) writes a natural Nepali news-reader script from the article text only.
No key / failure -> deterministic fallback built from the article text."""
import datetime as dt
import json
import logging
import re
from zoneinfo import ZoneInfo

import requests

from . import config, seo, tts

log = logging.getLogger("script")
DIG = str.maketrans("0123456789", "०१२३४५६७८९")
BS_MONTHS = ["बैशाख", "जेठ", "असार", "श्रावण", "भदौ", "असोज", "कार्तिक", "मंसिर", "पौष", "माघ", "फागुन", "चैत्र"]
WEEKDAYS = ["सोमबार", "मंगलबार", "बुधबार", "बिहीबार", "शुक्रबार", "शनिबार", "आइतबार"]
ORDINALS = ["पहिलो", "दोस्रो", "तेस्रो", "चौथो", "पाँचौँ", "छैटौँ", "सातौँ", "आठौँ"]
CONNECT = ["", "अब अर्को समाचार।", "अब अर्को खबर।", "यता, ", "अर्कोतर्फ, ", "अब अन्य समाचारतर्फ लागौँ।",
           "यस्तै, ", "अन्त्यमा अर्को समाचार।"]


def today_ne():
    """('२०८३ मंसिर २४ गते शुक्रबार', '२४ मंसिर') in Bikram Sambat, Nepal time."""
    d = dt.datetime.now(ZoneInfo(config.TZ)).date()
    wd = WEEKDAYS[d.weekday()]
    try:
        import nepali_datetime
        b = nepali_datetime.date.from_datetime_date(d)
        day, mon = str(b.day).translate(DIG), BS_MONTHS[b.month - 1]
        return f"{str(b.year).translate(DIG)} {mon} {day} गते {wd}", f"{day} {mon}"
    except Exception:
        s = d.strftime("%d-%m-%Y").translate(DIG)
        return f"{s} {wd}", s


def today_bs_en():
    """'poush14gate 2083' in Romanized Bikram Sambat (Nepal time)."""
    d = dt.datetime.now(ZoneInfo(config.TZ)).date()
    try:
        import nepali_datetime
        b = nepali_datetime.date.from_datetime_date(d)
        return f"{b.strftime('%B').lower()}{b.day}gate {b.year}"
    except Exception:
        return d.strftime("%Y-%m-%d")


def _fallback_story(item, idx):
    text = item.summary if len(item.summary) > 80 else (item.body or item.summary)
    if text.startswith(item.title[:25]) and item.body:
        text = item.body
    narr = seo._fit_sentences(text, 300) if text else item.title
    if len(narr) < 60:
        narr = f"{item.title}। {narr}"
    return {"headline": seo._trim(item.title, 62),
            "narration": f"{CONNECT[idx % len(CONNECT)]} {narr}".strip()}


def _gemini(items):
    blocks = "\n\n".join(f"[{i}] SOURCE: {it.source}\nTITLE: {it.title}\nTEXT: {(it.body or it.summary)[:1200]}"
                         for i, it in enumerate(items))
    prompt = f"""You are the script writer for a Nepali TV news bulletin ("{config.CHANNEL_NAME_NE}").
Using ONLY facts present in the articles below (never invent names, numbers, quotes or causes),
write the bulletin as JSON:

{{"stories":[{{"id":<article number>,"headline":"...","narration":"..."}}, ...],
  "intro_line":"one Nepali sentence teasing today's top story",
  "description":"3 Nepali lines + 1 English line summarising today's bulletin for search",
  "tags":[12-18 mixed Nepali/English YouTube tags, each < 30 chars],
  "keywords":[8-12 search phrases, Nepali + English],
  "hashtags":["#NepalNews","#नेपालीसमाचार","#TodayNews"]}}

Rules:
- Order stories by importance (most important first); include every article.
- Write fluent, standard Nepali used in Nepal. Headlines and narration must be in Nepali Devanagari.
- Correct Nepali spelling, grammar, vowel signs (मात्रा), conjuncts, and case endings. Do not invent
  words or use phonetic spellings. Silently proofread every headline and narration before returning.
- Use the correct ordinal ending "औँ" (for example, "१०औँ"), never "औं". Never merge titles or
  abbreviations into a name; omit an uncertain title instead of forming a malformed word.
- Copy names, places, organizations, dates, and numbers exactly as written in the source. Keep a
  proper name in its original script; if it appears only in English, keep it in English rather than
  guessing a Devanagari spelling. Never guess or alter a fact to improve the wording.
- Keep headlines close to the source title; only correct clear spelling/grammar errors and shorten
  without changing its meaning. If uncertain about a word or name, copy the source wording exactly.
- Preserve uncertainty: do not turn a forecast, allegation, or possibility into a confirmed fact.
- Never name the news outlet, website or newspaper an article came from (no "अनुसार <outlet>",
  no "स्रोत"), in headlines, narration or description.
- headline: Nepali, max 55 characters, no quotes, no trailing punctuation.
- narration: spoken Nepali in a clear, brisk professional news-reader style, 30-40 words, 2-3 short
  sentences, ending with "।". No bullet points, URLs, emoji or brackets. Use simple, familiar words.
  From the 2nd story on, begin with a short natural bridge ("अब अर्को समाचार।", "यता,", "अर्कोतर्फ,").
- Before returning JSON, check that each sentence is grammatical Nepali and that no word has an
  incorrect matra, joined honorific, or inconsistent spelling.
- Neutral tone. For allegations say "आरोप छ" / "भनिएको छ"; do not take sides.
- Do not add information from memory or outside the supplied articles.

ARTICLES:
{blocks}

Return ONLY the JSON."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    last = None
    for model in config.GEMINI_MODELS:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              headers={"x-goog-api-key": config.GEMINI_API_KEY}, json=body, timeout=120)
            r.raise_for_status()
            raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
            by_id = {int(s["id"]): s for s in data["stories"] if s.get("headline") and len(s.get("narration", "")) > 40}
            if len(by_id) < max(2, len(items) // 2):
                raise ValueError("too few usable stories")
            return data, by_id
        except Exception as e:
            last = e
            log.warning("Gemini model %s failed: %s", model, e)
    raise last


def write(items):
    """Returns (ordered stories [{item, headline, narration}], extras dict)."""
    extras, by_id, order = {}, {}, list(range(len(items)))
    if config.GEMINI_API_KEY:
        try:
            data, by_id = _gemini(items)
            order = [int(s["id"]) for s in data["stories"] if int(s["id"]) in by_id]
            order += [i for i in range(len(items)) if i not in order and i in by_id]
            extras = {k: data.get(k) for k in ("intro_line", "description", "tags", "keywords", "hashtags")}
        except Exception as e:
            log.warning("Gemini script failed, using fallback: %s", e)
            by_id, order = {}, list(range(len(items)))
    stories = []
    for pos, i in enumerate(order):
        s = by_id.get(i) or _fallback_story(items[i], pos)
        stories.append({"item": items[i], "headline": seo._trim(s["headline"], 62),
                        "narration": tts.clean(s["narration"])})
    return stories, extras


def greeting(date_full):
    return (f"नमस्कार! {config.CHANNEL_NAME_NE} मा तपाईंलाई स्वागत छ। "
            f"{date_full} का मुख्य समाचारहरू यस प्रकार छन्।")


def headline_line(n, headline):
    return f"{headline.rstrip('।')}।"


def outro_text():
    return (f"यतिमै आजका मुख्य समाचार समाप्त भयो। यस्तै ताजा समाचारका लागि {config.CHANNEL_NAME_NE} च्यानल "
            "सब्सक्राइब गर्नुहोस्, र बेल आइकन थिच्न नभुल्नुहोला। हामीसँग रहनुभएकोमा धन्यवाद। नमस्कार!")
