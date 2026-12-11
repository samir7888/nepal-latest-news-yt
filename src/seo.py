"""Short card text + YouTube SEO metadata.

With GEMINI_API_KEY set (free Google AI Studio key), Gemini writes a tight Nepali headline/summary and the SEO
package (title, description, tags, keywords) strictly from the article text.
Without a key a deterministic fallback is used, so the pipeline never stops."""
import json
import logging
import re

from . import config, state

log = logging.getLogger("seo")

BASE_TAGS = ["Nepal news", "Nepali news", "नेपाली समाचार", "ताजा खबर", "आजको समाचार",
             "Nepal", "नेपाल", "News Shorts", "Shorts", "breaking news Nepal", "Nepal samachar"]
STOP = set("र यो त्यो मा को का की ले लाई बाट पनि छ छन् हो थियो गरे गर्ने भने तर वा एक यस उस नै हुन "
           "हुने भएको गरेको गर्न दिए दिएको सम्म अनुसार लागि बारे".split())


def _trim(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-–") + "…"


def _sentences(text):
    return [s.strip() for s in re.split(r"(?<=[।?!\.])\s+", text) if len(s.strip()) > 15]


def _fit_sentences(text, limit):
    out = ""
    for s in _sentences(text):
        if len(out) + len(s) + 1 > limit:
            break
        out = f"{out} {s}".strip()
    return out or _trim(text, limit)


def _fallback(item):
    text = item.summary if len(item.summary) > 60 else (item.body or item.summary)
    # RSS descriptions often just repeat the title; prefer body when so
    if text.startswith(item.title[:25]) and item.body:
        text = item.body
    summary = _fit_sentences(text, 210) if text else item.title
    headline = _trim(item.title, 70)
    words = [w for w in state.tokens(item.title) if w not in STOP and len(w) > 2]
    tags = list(dict.fromkeys(words[:8] + BASE_TAGS))
    return {
        "headline": headline, "summary": summary,
        "title": _trim(f"{headline} | Nepal News", 92) + " #Shorts",
        "description": "",
        "tags": tags, "keywords": words[:10] + ["Nepal news today", "नेपाली समाचार"],
        "hashtags": ["#Shorts", "#NepalNews", "#नेपालीसमाचार"],
    }


def _gemini(item):
    import requests
    article = (item.body or item.summary)[:2200]
    prompt = f"""You edit a Nepali news YouTube Shorts channel. Using ONLY the facts in the article below
(never invent names, numbers, quotes or causes), return a JSON object with these keys:

headline  - Nepali, punchy, max 60 characters, no quotes, no trailing punctuation
summary   - Nepali, 2 short sentences, max 190 characters, plain facts, ends with "।"
title     - YouTube title, max 85 characters, Nepali headline wording, with 1 English keyword
            phrase if natural (e.g. "Nepal"), WITHOUT hashtags
description - 3-4 lines: Nepali summary, one line in English summarising the story for search,
            then a blank line. Do not include hashtags or source here (added automatically)
tags      - 12-18 YouTube tags mixing Nepali and English, specific to this story (people, places,
            institutions, topic) plus a few general ones; each under 30 chars
keywords  - 6-10 search keyword phrases people would type for this story (Nepali + English)
hashtags  - 3 hashtags, first "#Shorts"

Article source: {item.source}
Article title: {item.title}
Article text: {article}

Return ONLY the JSON."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"}}
    last = None
    for model in config.GEMINI_MODELS:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": config.GEMINI_API_KEY}, json=body, timeout=60)
            r.raise_for_status()
            raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
            for k in ("headline", "summary", "title", "description", "tags", "keywords", "hashtags"):
                if k not in data:
                    raise ValueError(f"missing {k}")
            return data
        except Exception as e:
            last = e
            log.warning("Gemini model %s failed: %s", model, e)
    raise last


def fit_tags(tags):
    """YouTube: total tag characters must stay <= 500."""
    out, total = [], 0
    for t in dict.fromkeys(list(tags) + BASE_TAGS):
        t = t.strip().lstrip("#")[:30]
        cost = len(t) + (3 if " " in t else 1)
        if t and total + cost <= 480:
            out.append(t)
            total += cost
    return out


def build(item):
    meta = _fallback(item)
    if config.GEMINI_API_KEY:
        try:
            meta.update(_gemini(item))
        except Exception as e:  # network, quota, bad JSON -> fallback still ships
            log.warning("Gemini SEO failed, using fallback: %s", e)

    meta["headline"] = _trim(meta["headline"], 70)
    meta["summary"] = _trim(meta["summary"], 230)
    hashtags = [h if h.startswith("#") else "#" + h for h in meta["hashtags"]][:3]
    if "#Shorts" not in hashtags:
        hashtags.insert(0, "#Shorts")
    title = re.sub(r"#\S+", "", meta["title"]).strip()
    meta["title"] = _trim(title, 90) + " #Shorts"

    desc = meta["description"].strip() or meta["summary"]
    kw_tags = " ".join("#" + re.sub(r"[^\wऀ-ॿ]", "", k) for k in meta["keywords"][:5]
                       if re.sub(r"[^\wऀ-ॿ]", "", k))
    meta["description"] = (
        f"{desc}\n\n"
        f"📰 स्रोत / Source: {item.source}\n🔗 {item.url}\n\n"
        f"Subscribe for fresh Nepali news every 2 hours ➜ {config.CHANNEL_HANDLE}\n\n"
        f"{' '.join(hashtags[:3])}\n"
        f"{kw_tags}\n\n"
        "Keywords: " + ", ".join(meta["keywords"])
    )[:4900]

    tags = fit_tags(meta["tags"])
    meta["tags"] = tags
    return meta
