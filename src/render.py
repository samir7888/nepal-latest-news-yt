"""Compose the 1080x1920 Short:  image / headline bar / text card / ticker / image / footer."""
import asyncio
import datetime as dt
import logging
import math
import subprocess
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import config, music

log = logging.getLogger("render")
W, H = config.W, config.H
FONTS = config.ASSETS / "fonts"
RED, DARK, WHITE, INK = (200, 16, 30), (14, 14, 18), (255, 255, 255), (20, 20, 24)

# layout (y coordinates)
TAG_Y, TAG_H = 610, 62
HEAD_Y, HEAD_H = 672, 150
TOP_H = HEAD_Y
CARD_Y, CARD_H = 822, 440
TICK_Y, TICK_H = CARD_Y + CARD_H, 54
BOT_Y = TICK_Y + TICK_H
BOT_H = 1868 - BOT_Y
FOOT_Y = 1868
# Phones taller than 9:16 (19.5:9, 20:9) show the Short zoomed to full height,
# trimming ~100 px from each side. Every piece of text stays inside this margin.
SAFE_X = 120

BS_MONTHS = ["बैशाख", "जेठ", "असार", "श्रावण", "भदौ", "असोज", "कार्तिक", "मंसिर", "पौष", "माघ", "फागुन", "चैत्र"]
_DIGITS = str.maketrans("0123456789", "०१२३४५६७८९")


def font(size, weight="Bold"):
    family = config.FONT_FAMILY.casefold()
    font_weight = "SemiBold" if weight == "SemiBold" else weight
    files = {
        "mukta": {"Regular": "Mukta-Regular.ttf", "Medium": "Mukta-Medium.ttf",
                  "Bold": "Mukta-Bold.ttf", "SemiBold": "Mukta-Bold.ttf"},
        "hind": {"Regular": "Hind-Regular.ttf", "Medium": "Hind-Medium.ttf",
                 "Bold": "Hind-Bold.ttf", "SemiBold": "Hind-Bold.ttf"},
        "noto sans devanagari": {"Regular": "NotoSansDevanagari-Variable.ttf",
                                 "Medium": "NotoSansDevanagari-Variable.ttf",
                                 "Bold": "NotoSansDevanagari-Variable.ttf",
                                 "SemiBold": "NotoSansDevanagari-Variable.ttf"},
        "poppins": {"Regular": "Poppins-Medium.ttf", "Medium": "Poppins-Medium.ttf",
                    "Bold": "Poppins-Bold.ttf", "SemiBold": "Poppins-Bold.ttf"},
    }
    if family not in files:
        raise ValueError(f"Unknown FONT_FAMILY {config.FONT_FAMILY!r}; choose Mukta, Hind, Noto Sans Devanagari, or Poppins")
    if font_weight not in files[family]:
        font_weight = "Regular"
    result = ImageFont.truetype(str(FONTS / files[family][font_weight]), size)
    if family == "noto sans devanagari":
        result.set_variation_by_name(font_weight)
    return result


def nepali_date() -> str:
    today = dt.datetime.now(ZoneInfo("Asia/Kathmandu")).date()
    try:
        import nepali_datetime
        b = nepali_datetime.date.from_datetime_date(today)
        return f"{b.day}".translate(_DIGITS) + " " + BS_MONTHS[b.month - 1]
    except Exception:
        return today.strftime("%d-%m").translate(_DIGITS)


def cover(im: Image.Image, w, h, focus=0.4) -> Image.Image:
    """Resize+crop to exactly w x h (focus biases the vertical crop toward the top, where faces are)."""
    s = max(w / im.width, h / im.height)
    im = im.resize((math.ceil(im.width * s), math.ceil(im.height * s)), Image.LANCZOS)
    x = (im.width - w) // 2
    y = int((im.height - h) * focus)
    return im.crop((x, y, x + w, y + h))


def second_from_first(im: Image.Image) -> Image.Image:
    """Only one usable photo? Make a visibly different crop (tight zoom, other region)."""
    w, h = im.size
    z = 0.62
    cw, ch = int(w * z), int(h * z)
    box = (w - cw, h - ch, w, h) if w >= h else (0, h - ch, cw, h)
    return ImageEnhance.Color(im.crop(box)).enhance(0.85)


def wrap(draw, text, fnt, max_w):
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=fnt) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def fit(draw, text, max_w, max_h, sizes, weight, line_gap=1.42, max_lines=None):
    for s in sizes:
        f = font(s, weight)
        lines = wrap(draw, text, f, max_w)
        lh = int(s * line_gap)
        if len(lines) * lh <= max_h and (max_lines is None or len(lines) <= max_lines):
            return f, lines, lh
    f = font(sizes[-1], weight)
    lh = int(sizes[-1] * line_gap)
    lines = wrap(draw, text, f, max_w)
    keep = max(1, max_h // lh)
    if len(lines) > keep:  # last resort: cut and ellipsize (summary is normally pre-trimmed)
        lines = lines[:keep]
        lines[-1] = lines[-1].rstrip(" ,;।") + "…"
    return f, lines, lh


def make_overlay(headline, summary, source=None) -> Image.Image:
    """`source` is accepted for compatibility but never drawn: no outlet credit on screen."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    # --- tag row: "News Shorts" + Nepali date chip, sitting on the photo's bottom edge
    tf = font(30, "Bold")
    tw = int(d.textlength(config.CHANNEL_TAG, font=tf)) + 48
    x0 = SAFE_X - 6
    d.rounded_rectangle((x0, TAG_Y + 4, x0 + tw, TAG_Y + TAG_H - 2), radius=12, fill=RED)
    d.text((x0 + tw / 2, TAG_Y + TAG_H / 2 + 1), config.CHANNEL_TAG, font=tf, fill=WHITE, anchor="mm")
    date = nepali_date()
    df = font(32, "Bold")
    dw = int(d.textlength(date, font=df)) + 48
    x1 = W - SAFE_X + 6
    d.rounded_rectangle((x1 - dw, TAG_Y + 4, x1, TAG_Y + TAG_H - 2), radius=12, fill=RED)
    d.text((x1 - dw / 2, TAG_Y + TAG_H / 2 + 1), date, font=df, fill=WHITE, anchor="mm")

    # --- headline bar (red, white bold text, up to 2 lines)
    d.rectangle((0, HEAD_Y, W, HEAD_Y + HEAD_H), fill=RED)
    f, lines, lh = fit(d, headline, W - 2 * SAFE_X, HEAD_H - 20, range(62, 37, -2), "Bold", 1.38, max_lines=2)
    y = HEAD_Y + (HEAD_H - lh * len(lines)) / 2 + lh / 2
    for ln in lines:
        d.text((W / 2, y), ln, font=f, fill=WHITE, anchor="mm")
        y += lh

    # --- white body card with dark text: max contrast
    d.rectangle((0, CARD_Y, W, CARD_Y + CARD_H), fill=WHITE)
    d.rectangle((0, CARD_Y, 14, CARD_Y + CARD_H), fill=RED)
    pad = SAFE_X
    f, lines, lh = fit(d, summary, W - pad * 2, CARD_H - 50, range(54, 33, -2), "Bold", 1.5)
    y = CARD_Y + (CARD_H - lh * len(lines)) / 2 + lh / 2
    for ln in lines:
        d.text((pad, y), ln, font=f, fill=INK, anchor="lm")
        y += lh

    # --- footer: channel handle only (centred, inside the safe area)
    d.rectangle((0, FOOT_Y, W, H), fill=DARK)
    ff = font(26, "Medium")
    d.text((W / 2, (FOOT_Y + H) / 2), config.CHANNEL_HANDLE, font=ff, fill=WHITE, anchor="mm")
    return im


def make_ticker() -> tuple[Image.Image, int]:
    """Seamless red strip with repeating 'NEW RELEASE' text; returns (image, loop period px)."""
    f = font(26, "Bold")
    unit = "NEW RELEASE   |   "
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    uw = int(d0.textlength(unit, font=f))
    reps = math.ceil((W + uw) / uw) + 1
    strip = Image.new("RGB", (uw * reps, TICK_H), RED)
    d = ImageDraw.Draw(strip)
    for i in range(reps):
        d.text((i * uw, TICK_H / 2), unit, font=f, fill=WHITE, anchor="lm")
    return strip, uw


def duration_for(text: str) -> float:
    words = len(text.split())
    return max(config.MIN_SECONDS, min(config.MAX_SECONDS, 5 + words / 2.6))


async def _tts(text, path):
    import edge_tts
    await edge_tts.Communicate(text, config.TTS_VOICE).save(str(path))


def _probe(path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return float(out.stdout.strip())


def render(meta: dict, source: str, images: list, out_path: Path) -> Path:
    """images: list of PIL images (1 or 2). Returns the written mp4 path."""
    top = images[0]
    bottom = images[1] if len(images) > 1 else second_from_first(images[0])
    dur = duration_for(meta["summary"])

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        voice = None
        if config.VOICEOVER:
            try:
                voice = td / "voice.mp3"
                asyncio.run(_tts(f"{meta['headline']}। {meta['summary']}", voice))
                dur = max(config.MIN_SECONDS, min(config.MAX_SECONDS, _probe(voice) + 1.5))
            except Exception as e:
                log.warning("voiceover failed (%s) - music only", e)
                voice = None

        cover(top, W, TOP_H, 0.25).save(td / "top.jpg", quality=93)
        cover(bottom, W, BOT_H, 0.4).save(td / "bot.jpg", quality=93)
        make_overlay(meta["headline"], meta["summary"], source).save(td / "overlay.png")
        strip, period = make_ticker()
        strip.save(td / "ticker.png")

        zt, zb = 0.08, 0.08
        graph = f"""
color=c=black:s={W}x{H}:r={config.FPS}:d={dur:.2f}[bg];
[0:v]scale=w='trunc({W}*(1+{zt}*t/{dur:.2f})/2)*2':h='trunc({TOP_H}*(1+{zt}*t/{dur:.2f})/2)*2':eval=frame,crop={W}:{TOP_H}[top];
[1:v]scale=w='trunc({W}*(1+{zb}*(1-t/{dur:.2f}))/2)*2':h='trunc({BOT_H}*(1+{zb}*(1-t/{dur:.2f}))/2)*2':eval=frame,crop={W}:{BOT_H}[bot];
[bg][top]overlay=0:0[v1];
[v1][bot]overlay=0:{BOT_Y}[v2];
[v2][2:v]overlay=0:0[v3];
[v3][3:v]overlay=x='-mod(t*170,{period})':y={TICK_Y}:shortest=1,setsar=1,format=yuv420p[v];
"""
        inputs = ["-loop", "1", "-framerate", str(config.FPS), "-t", f"{dur:.2f}", "-i", str(td / "top.jpg"),
                  "-loop", "1", "-framerate", str(config.FPS), "-t", f"{dur:.2f}", "-i", str(td / "bot.jpg"),
                  "-loop", "1", "-framerate", str(config.FPS), "-t", f"{dur:.2f}", "-i", str(td / "overlay.png"),
                  "-loop", "1", "-framerate", str(config.FPS), "-t", f"{dur:.2f}", "-i", str(td / "ticker.png"),
                  "-stream_loop", "-1", "-i", music.pick()]
        vol = config.MUSIC_VOLUME * (0.45 if voice else 1.0)
        fade = f"afade=t=in:d=1,afade=t=out:st={dur - 1.8:.2f}:d=1.8"
        if voice:
            inputs += ["-i", str(voice)]
            graph += (f"[4:a]volume={vol:.3f},{fade}[m];[5:a]volume=1.6,adelay=600|600[vo];"
                      f"[m][vo]amix=inputs=2:duration=first:normalize=0,atrim=0:{dur:.2f}[a]")
        else:
            graph += f"[4:a]volume={vol:.3f},atrim=0:{dur:.2f},{fade}[a]"

        filter_graph = graph.strip().replace("\n", "")
        cmd = ["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", filter_graph,
               "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(config.FPS), "-aspect", "9:16",
               "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out_path)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("ffmpeg failed:\n" + r.stderr[-1500:])
    log.info("rendered %s (%.1fs)", out_path.name, dur)
    return out_path
