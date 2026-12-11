"""Fetch the latest Nepali news (RSS), then pull text + two usable images per story."""
import calendar
import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
from PIL import Image

from . import config

log = logging.getLogger("sources")
_S = requests.Session()
_S.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "ne,en;q=0.8"})

_BAD_IMG = re.compile(r"(logo|favicon|sprite|avatar|icon|banner|advert|/ads?/|placeholder|"
                      r"default|blank|pixel|tracking|loader|whatsapp|facebook|twitter)", re.I)


@dataclass
class Item:
    source: str
    title: str
    url: str
    published: float
    summary: str = ""
    image_urls: list = field(default_factory=list)
    body: str = ""


def _get(url, **kw):
    r = _S.get(url, timeout=config.HTTP_TIMEOUT, **kw)
    r.raise_for_status()
    return r


def _clean(html: str) -> str:
    txt = BeautifulSoup(html or "", "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", txt).strip()


def _discover_feed(home: str):
    try:
        soup = BeautifulSoup(_get(home).text, "html.parser")
        for l in soup.find_all("link", rel="alternate"):
            if "rss" in (l.get("type") or "") or "atom" in (l.get("type") or ""):
                return urljoin(home, l["href"])
    except Exception as e:
        log.debug("discover failed %s: %s", home, e)
    return None


def _feed_images(e):
    urls = []
    for m in e.get("media_content", []) + e.get("media_thumbnail", []):
        if m.get("url"):
            urls.append(m["url"])
    for l in e.get("links", []):
        if l.get("type", "").startswith("image") and l.get("href"):
            urls.append(l["href"])
    html = (e.get("content") or [{}])[0].get("value", "") + e.get("summary", "")
    for img in BeautifulSoup(html, "html.parser").find_all("img"):
        if img.get("src"):
            urls.append(img["src"])
    return urls


NPT_OFFSET = 5 * 3600 + 45 * 60


def _sane_time(ts: float) -> float:
    """Some Nepali feeds stamp Nepal time without a timezone, which parses as UTC and
    puts the story 5h45m in the future - so that outlet always looked "newest" and won
    every slot. Pull such timestamps back to real time."""
    now = time.time()
    if ts > now + 600:
        ts -= NPT_OFFSET
    return min(ts, now)


def fetch_latest():
    """Return recent items from all sources, newest first."""
    items, cutoff = [], time.time() - config.MAX_ITEM_AGE_HOURS * 3600
    for name, feed, home in config.SOURCES:
        parsed = None
        for url in (feed, None):
            try:
                if url is None:
                    url = _discover_feed(home)
                    if not url:
                        break
                parsed = feedparser.parse(_get(url).content)
                if parsed.entries:
                    break
            except Exception as e:
                log.warning("%s: feed %s failed (%s)", name, url, e)
        if not parsed or not parsed.entries:
            log.warning("%s: no entries, skipping", name)
            continue
        n = 0
        for e in parsed.entries[:25]:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            published = _sane_time(calendar.timegm(ts) if ts else time.time())
            if published < cutoff or not e.get("link") or not e.get("title"):
                continue
            items.append(Item(name, _clean(e["title"]), e["link"], published,
                              summary=_clean(e.get("summary", "")),
                              image_urls=_feed_images(e)))
            n += 1
        log.info("%s: %d fresh items", name, n)
    by = {}
    for i in items:
        by[i.source] = by.get(i.source, 0) + 1
    log.info("sources with fresh news: %d/%d %s", len(by), len(config.SOURCES), by)
    items.sort(key=lambda i: i.published, reverse=True)
    return items


def enrich(item: Item):
    """Open the article page: collect og:image + in-article images and body text."""
    try:
        html = _get(item.url).text
    except Exception as e:
        log.warning("article fetch failed %s: %s", item.url, e)
        return item
    soup = BeautifulSoup(html, "html.parser")
    imgs = []
    for p in ("og:image", "twitter:image"):
        m = soup.find("meta", property=p) or soup.find("meta", attrs={"name": p})
        if m and m.get("content"):
            imgs.append(urljoin(item.url, m["content"]))
    scope = soup.find("article") or soup.find("main") or soup
    for img in scope.find_all("img"):
        src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
        if not src and img.get("srcset"):
            src = img["srcset"].split(",")[-1].split()[0]
        if src and not src.startswith("data:"):
            imgs.append(urljoin(item.url, src))
    paras = [re.sub(r"\s+", " ", p.get_text(" ")).strip() for p in scope.find_all("p")]
    item.body = " ".join(p for p in paras if len(p) > 40)[:2500]
    item.image_urls = imgs + item.image_urls  # page images first (usually larger)
    return item


def _ahash(im: Image.Image) -> int:
    g = im.convert("L").resize((8, 8))
    px = list(g.getdata())
    avg = sum(px) / 64
    return sum(1 << i for i, p in enumerate(px) if p > avg)


def download_images(item: Item, want=2, min_side=380):
    """Download up to `want` distinct, decent-sized images. Returns list of PIL images."""
    got, hashes, seen_urls = [], [], set()
    for u in item.image_urls:
        if len(got) >= want:
            break
        base = urlparse(u).path
        if u in seen_urls or _BAD_IMG.search(base) or base.lower().endswith((".svg", ".gif")):
            continue
        seen_urls.add(u)
        try:
            r = _get(u)
            if len(r.content) < 15_000:
                continue
            im = Image.open(io.BytesIO(r.content))
            im.load()
            im = im.convert("RGB")
        except Exception:
            continue
        if min(im.size) < min_side or max(im.size) / min(im.size) > 3.2:
            continue
        h = _ahash(im)
        if any(bin(h ^ o).count("1") < 7 for o in hashes):  # near-duplicate (resized copy)
            continue
        hashes.append(h)
        got.append(im)
    return got
