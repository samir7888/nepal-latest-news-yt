#!/usr/bin/env python3
"""Nepali news -> YouTube: Shorts at peak times + 2-3 min bulletin twice a day (Nepal time).

  python main.py auth                     one-time YouTube login
  python main.py schedule                 daemon: Shorts 07:00/11:00/14:00/17:00/22:00, bulletin 08:00/20:00 (NPT)
  python main.py run --kind short|long    run one job now (cron / GitHub Actions use this)
  python main.py run --kind long --dry-run   render only, no upload, nothing marked as used
  python main.py demo | demo-long         offline test videos from synthetic news
"""
import argparse
import datetime as dt
try:
    import fcntl
except ImportError:
    fcntl = None
import logging
import random
import re
import sys
import time
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter

from src import config, render, seo, sources, state, trending

log = logging.getLogger("main")
MAX_CANDIDATES = 6


def cycle(dry_run=False):
    """One YouTube Short."""
    state.purge()  # drop anything older than the 2-day TTL
    if not dry_run and state.uploads_last_24h() >= config.MAX_UPLOADS_PER_DAY:
        log.warning("daily upload cap (%d) reached - skipping this cycle", config.MAX_UPLOADS_PER_DAY)
        return None

    items = sources.fetch_latest()
    fresh = [i for i in items if not state.is_seen(i.url, i.title, "short")]
    log.info("%d items fetched, %d not used before", len(items), len(fresh))

    # trending priority: best story first, repeats of recent videos skipped/penalised
    ranked = trending.rank(fresh, "short")

    tried = 0
    for story in ranked:
        if tried >= MAX_CANDIDATES:
            break
        for item in story.items[:3]:  # other outlets' versions if one has no usable photo
            if state.is_seen(item.url, item.title, "short"):
                continue
            tried += 1
            try:
                sources.enrich(item)
                imgs = sources.download_images(item)
                if not imgs:
                    log.info("skip (no usable image): %s", item.title)
                    if not dry_run:
                        state.mark_seen(item.url, item.title, "short")
                    continue
                meta = seo.build(item)
                slug = re.sub(r"\W+", "", item.source)
                out = config.OUTPUT_DIR / f"{int(time.time())}_{slug}.mp4"
                render.render(meta, item.source, imgs, out)
                log.info("picked (trend score %.1f, %s): %s", story.score, story.category, item.title)
                if dry_run:
                    log.info("DRY RUN ok: %s\n  title: %s", out, meta["title"])
                    return out
                from src import uploader
                vid = uploader.upload(out, meta, kind="short")
                try:
                    from src import facebook_uploader
                    if facebook_uploader.enabled():
                        facebook_uploader.upload(out, meta, kind="short")
                except Exception as e:
                    log.warning("Facebook upload failed (YouTube upload already succeeded): %s", e)
                for sib in story.items:  # same event from every outlet is now "used"
                    state.mark_seen(sib.url, sib.title, "short")
                state.record_upload(vid, item.url, "short", item.source, story.title, story.category)
                return vid
            except Exception as e:
                log.exception("failed on %s", item.url)
                if "quotaExceeded" in str(e):
                    log.warning("YouTube quota exceeded - stopping cycle without marking stories seen")
                    return None
                if not dry_run:
                    state.mark_seen(item.url, item.title, "short")  # don't retry a broken story forever
            break  # rendered or failed hard: move to the next story
    log.warning("nothing published this cycle")
    return None


def run_kind(kind, dry_run=False):
    lock = open(config.DATA_DIR / f".lock_{kind}", "w")  # never run two jobs of a kind at once
    try:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            import msvcrt
            lock.write("0")
            lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except (BlockingIOError, OSError):
        log.warning("another %s job is in progress - skipping", kind)
        lock.close()
        return None
    if kind == "short":
        return cycle(dry_run)
    from src import longform
    return longform.run(dry_run)


def _slots(now):
    """Upcoming (datetime, kind) slots today and tomorrow in Nepal time."""
    out = []
    for day in (0, 1):
        d = (now + dt.timedelta(days=day)).date()
        for kind, times in (("short", config.SHORT_TIMES), ("long", config.LONG_TIMES)):
            for hm in times:
                h, m = map(int, hm.split(":"))
                at = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=now.tzinfo)
                if at > now:
                    out.append((at, kind))
    return sorted(out)


def schedule_forever(dry_run=False):
    tz = ZoneInfo(config.TZ)
    while True:
        at, kind = _slots(dt.datetime.now(tz))[0]
        log.info("next job: %s at %s (Nepal time)", kind, at.strftime("%a %H:%M"))
        while (left := (at - dt.datetime.now(tz)).total_seconds()) > 0:
            time.sleep(min(30, left))
        try:
            run_kind(kind, dry_run)
        except Exception:
            log.exception("%s job crashed", kind)
        time.sleep(5)


def _fake_img(c1, c2, seed, size=(1600, 1000)):
    rnd = random.Random(seed)
    im = Image.new("RGB", size)
    d = ImageDraw.Draw(im)
    for y in range(size[1]):
        t = y / size[1]
        d.line([(0, y), (size[0], y)], fill=tuple(int(c1[k] * (1 - t) + c2[k] * t) for k in range(3)))
    for _ in range(14):
        x, y, r = rnd.randint(0, size[0]), rnd.randint(0, size[1]), rnd.randint(60, 260)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rnd.randint(40, 230) for _ in range(3)))
    return im.filter(ImageFilter.GaussianBlur(6))


def demo():
    item = sources.Item("Demo News", "अर्थमन्त्रीलाई इमेलमार्फत घुस उजुरी गर्न सकिने", "https://example.com/a",
                        time.time(), summary="अब सरकारी कर्मचारीले घुस मागेमा अर्थमन्त्रीको इमेल मा उजुरी गर्न सक्छन्। "
                        "घोषणा भएको ६ घण्टामै १६६ उजुरी दर्ता भइसकेका छन्।")
    meta = seo.build(item)
    out = config.OUTPUT_DIR / "demo.mp4"
    render.render(meta, item.source, [_fake_img((30, 60, 120), (200, 140, 60), 1), _fake_img((90, 40, 60), (20, 20, 40), 2)], out)
    print(out)


def demo_long():
    """Offline bulletin: synthetic stories + placeholder hum instead of speech (no network needed)."""
    import tempfile
    from src import longform
    config.TTS_BACKEND = "fake"
    news = [("सरकारले नयाँ आर्थिक नीति सार्वजनिक गर्‍यो", "सरकारले आज नयाँ आर्थिक नीति सार्वजनिक गरेको छ। नीतिमा रोजगारी सिर्जना र पूर्वाधार विकासलाई प्राथमिकता दिइएको छ। अर्थमन्त्रीले आगामी वर्षको लक्ष्य पनि सार्वजनिक गरे।"),
            ("अर्थमन्त्रीलाई इमेलमार्फत घुस उजुरी गर्न सकिने", "अब सरकारी कर्मचारीले घुस मागेमा अर्थमन्त्रीको इमेलमा उजुरी गर्न सक्ने भएका छन्। घोषणा भएको छ घण्टामै एक सय छयसट्ठी उजुरी दर्ता भएका छन्।"),
            ("त्रिभुवन विमानस्थलमा उडान ढिलाइ", "त्रिभुवन अन्तर्राष्ट्रिय विमानस्थलमा आज बिहानदेखि कुहिरोका कारण उडान ढिलाइ भएको छ। यात्रुले असुविधा भोगेको बताएका छन्। विमानस्थल प्रशासनले अवस्था सामान्य हुँदै गएको जनाएको छ।"),
            ("काठमाडौंमा चिसो बढ्यो", "काठमाडौं उपत्यकामा चिसो बढेको छ। मौसमविद्ले आगामी दुई दिन चिसो रहने जनाएका छन्। बिहानीको समयमा हुस्सु लाग्ने सम्भावना छ।")]
    stories = [{"headline": h, "narration": n, "source": f"Demo {i + 1}",
                "images": [_fake_img((20 + 40 * i, 60, 140 - 20 * i), (200, 120 + 20 * i, 50), 10 * i + j, (1600, 1000) if j != 1 else (800, 1000)) for j in range(3 if i != 3 else 1)],
                "item": sources.Item("Demo", h, "https://example.com", time.time())} for i, (h, n) in enumerate(news)]
    out = config.OUTPUT_DIR / "demo_long.mp4"
    with tempfile.TemporaryDirectory() as td:
        res = longform.produce(stories, out, td)
    print(out, f"{res['total']:.1f}s", res["chapters"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["auth", "run", "schedule", "demo", "demo-long", "fb-check"])
    ap.add_argument("--kind", choices=["short", "long"], default="short")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.cmd == "auth":
        from src import uploader
        return uploader.authorize()
    if a.cmd == "fb-check":
        from src import facebook_uploader
        ok, msg = facebook_uploader.check_token()
        print(msg)
        return 0 if ok else 1
    if a.cmd == "demo":
        return demo()
    if a.cmd == "demo-long":
        return demo_long()
    if a.cmd == "run":
        run_kind(a.kind, a.dry_run)
    else:
        schedule_forever(a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
