"""2-3 minute Nepali TV-style news bulletin (1920x1080).

Structure (like a real channel):  animated opening sting + logo  ->  story by story (Ken-Burns photos, lower-third, scrolling ticker, anchor voice)  ->  sign-off + subscribe card.
Each scene is drawn at full size, piped to ffmpeg as its own mp4 (rendered in parallel), then joined
with the concat demuxer (-c copy) and mixed with voice + music + stings."""
import logging
import math
import os
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

from . import config, longscript, music, seo, sources, state, trending, tts
from . import render as R

log = logging.getLogger("long")
W, H, FPS = config.LW, config.LH, 30
NAVY, NAVY2, RED, GOLD, WHITE = (7, 14, 44), (16, 34, 98), (204, 17, 34), (255, 196, 0), (255, 255, 255)
TICK_H, LABEL_W = 62, 250
PLATE = (round(W * 1.15), round(H * 1.15))
DIG = longscript.DIG
INTRO_S, GAP, TAIL_S = 5.0, 0.25, 4.5


# ------------------------------------------------------------------ drawing helpers
def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def lerp(a, b, t):
    return a + (b - a) * t


def blit(frame, layer, pos, a=1.0):
    if a <= 0.004:
        return
    if a >= 0.996:
        frame.paste(layer, pos, layer)
        return
    al = layer.getchannel("A").point(lambda v: int(v * a))
    frame.paste(layer.convert("RGB"), pos, al)


def fade(frame, a):  # a=1 visible, 0 black
    return frame if a >= 0.996 else Image.blend(Image.new("RGB", frame.size, (0, 0, 0)), frame, max(0.0, a))


def brand_bg():
    y = np.linspace(0, 1, H)[:, None, None]
    arr = (np.array(NAVY) * (1 - y) + np.array(NAVY2) * y) * np.ones((H, W, 3))
    xx, yy = np.linspace(-1, 1, W)[None, :], np.linspace(-1, 1, H)[:, None]
    arr *= (1 - 0.38 * np.clip(xx ** 2 + yy ** 2, 0, 1.6))[..., None]
    return Image.fromarray(arr.astype("uint8"))


def beams_layer():
    L = Image.new("RGBA", (W + 700, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    for x, w, a in [(100, 260, 26), (620, 120, 34), (1000, 380, 20), (1500, 160, 30), (1900, 300, 22)]:
        d.polygon([(x + 420, 0), (x + 420 + w, 0), (x + w, H), (x, H)], fill=(90, 130, 255, a))
    return L


def text_layer(text, size, fill=WHITE, weight="Bold", pad=8):
    f = R.font(size, weight)
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    w = int(d0.textlength(text, font=f)) + pad * 2
    L = Image.new("RGBA", (w, int(size * 1.7)), (0, 0, 0, 0))
    ImageDraw.Draw(L).text((pad, L.height / 2), text, font=f, fill=fill, anchor="lm")
    return L


def chip_layer(text, bg, fg, size, padx=36, h=None):
    f = R.font(size, "Bold")
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    w = int(d0.textlength(text, font=f)) + padx * 2
    h = h or int(size * 1.9)
    L = Image.new("RGBA", (w, h), bg + (255,))
    ImageDraw.Draw(L).text((w / 2, h / 2), text, font=f, fill=fg, anchor="mm")
    return L


def logo_layer():
    L = Image.new("RGBA", (1200, 330), (0, 0, 0, 0))
    d = ImageDraw.Draw(L)
    d.text((600, 100), "NEPAL", font=R.font(170, "Bold"), fill=WHITE, anchor="mm")
    d.text((600, 255), "LATEST NEWS", font=R.font(96, "Bold"), fill=GOLD, anchor="mm")
    return L


def make_plate(im: Image.Image) -> Image.Image:
    """Photo -> 1.15x oversize plate. Portrait/square photos get a blurred, darkened backdrop."""
    PW, PH = PLATE
    if im.width / im.height >= 1.38:
        return R.cover(im, PW, PH, 0.35)
    bg = R.cover(im, PW, PH, 0.35).filter(ImageFilter.GaussianBlur(34))
    bg = ImageEnhance.Brightness(bg).enhance(0.55)
    s = (PH * 0.94) / im.height
    fg = im.resize((max(1, round(im.width * s)), round(im.height * s)), Image.LANCZOS)
    bg.paste(fg, ((PW - fg.width) // 2, (PH - fg.height) // 2))
    return bg


def ken_burns(plate, p, zoom_in, fx, fy):
    PW, PH = plate.size
    k = 1.0 + 0.15 * ((1 - p) if zoom_in else p)
    bw, bh = W * k, H * k
    x0, y0 = (PW - bw) * lerp(fx[0], fx[1], p), (PH - bh) * lerp(fy[0], fy[1], p)
    return plate.resize((W, H), Image.BICUBIC, box=(x0, y0, x0 + bw, y0 + bh))


def make_ticker(headlines):
    f = R.font(32, "Bold")
    unit = "   •   ".join(headlines) + "   •   "
    uw = int(ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(unit, font=f))
    reps = math.ceil(W / max(uw, 1)) + 2
    strip = Image.new("RGB", (uw * reps, TICK_H), (140, 8, 22))
    d = ImageDraw.Draw(strip)
    for i in range(reps):
        d.text((i * uw, TICK_H / 2), unit, font=f, fill=WHITE, anchor="lm")
    return strip, uw


class Chrome:
    """Always-on broadcast furniture: channel bug, date chip, bottom gradient, scrolling ticker."""

    def __init__(self, headlines, date_short):
        self.strip, self.period = make_ticker(headlines)
        gh = 520
        self.bottom = Image.new("RGBA", (W, gh), (0, 0, 0, 0))
        grad = Image.linear_gradient("L").resize((W, gh - TICK_H))      # 0 top -> 255 bottom
        self.bottom.paste(Image.new("RGBA", (W, gh - TICK_H), (0, 0, 0, 225)), (0, 0), grad)
        d = ImageDraw.Draw(self.bottom)
        d.rectangle((0, gh - TICK_H, W, gh), fill=(140, 8, 22))
        d.rectangle((0, gh - TICK_H, LABEL_W, gh), fill=GOLD)
        d.text((LABEL_W / 2, gh - TICK_H / 2), "ताजा अपडेट", font=R.font(32, "Bold"), fill=NAVY, anchor="mm")
        self.top = Image.new("RGBA", (W, 170), (0, 0, 0, 0))
        top_grad = Image.linear_gradient("L").rotate(180).resize((W, 170))
        self.top.paste(Image.new("RGBA", (W, 170), (0, 0, 0, 170)), (0, 0), top_grad)
        bug = Image.new("RGBA", (470, 74), NAVY + (235,))
        bd = ImageDraw.Draw(bug)
        bd.rectangle((0, 0, 16, 74), fill=RED)
        bd.text((250, 38), "NEPAL LATEST NEWS", font=R.font(32, "Bold"), fill=WHITE, anchor="mm")
        self.top.paste(bug, (W - 470 - 50, 40), bug)
        chip = chip_layer(date_short, NAVY, GOLD, 34, padx=30, h=74)
        self.top.paste(chip, (50, 40), chip)

    def apply(self, f, tg, bottom=True):
        if bottom:
            f.paste(self.bottom, (0, H - self.bottom.height), self.bottom)
            off = int(tg * 140) % self.period
            f.paste(self.strip.crop((off, 0, off + W - LABEL_W, TICK_H)), (LABEL_W, H - TICK_H))
        f.paste(self.top, (0, 0), self.top)


# ------------------------------------------------------------------ scenes
class Scene:
    def __init__(self, dur):
        self.dur = round(dur * FPS) / FPS
        self.t0 = 0.0

    def setup(self, t0, chrome):
        self.t0, self.chrome = t0, chrome

    def frame(self, t):
        raise NotImplementedError


class Intro(Scene):
    def __init__(self, date_full):
        super().__init__(INTRO_S)
        self.date_full = date_full

    def setup(self, t0, chrome):
        super().setup(t0, chrome)
        self.bg, self.beams, self.logo = brand_bg(), beams_layer(), logo_layer()
        self.ne = text_layer(config.CHANNEL_NAME_NE, 76)
        self.chip = chip_layer("आजका मुख्य समाचार", RED, WHITE, 62, padx=48)
        self.date = chip_layer(self.date_full, GOLD, NAVY, 46, padx=36, h=self.chip.height)

    def frame(self, t):
        f = self.bg.copy()
        blit(f, self.beams, (-350 + int(t * 40), 0), 0.9)
        a = ease((t - 0.35) / 0.9)
        blit(f, self.logo, ((W - 1200) // 2, int(235 + (1 - a) * 70)), a)
        bw = int(ease((t - 0.9) / 0.8) * 760)
        ImageDraw.Draw(f).rectangle((W / 2 - bw / 2, 590, W / 2 + bw / 2, 602), fill=RED)
        a = ease((t - 1.5) / 0.7)
        blit(f, self.ne, ((W - self.ne.width) // 2, int(640 + (1 - a) * 30)), a)
        p = ease((t - 2.3) / 0.7)
        total = self.chip.width + 20 + self.date.width
        x = (W - total) // 2
        blit(f, self.chip, (int(lerp(-self.chip.width, x, p)), 800), 1)
        blit(f, self.date, (int(lerp(W, x + self.chip.width + 20, p)), 800), 1)
        return fade(f, (self.dur - t) / 0.4) if t > self.dur - 0.4 else f


class Board(Scene):
    """Anchor greeting + headline list; each row lights up as the anchor reads it."""

    def __init__(self, plate_src, headlines, reveals):
        super().__init__(reveals[-1][1] + 0.7)
        self.plate_src, self.headlines, self.reveals = plate_src, headlines, reveals  # reveals: [(start, end)]

    def setup(self, t0, chrome):
        super().setup(t0, chrome)
        bg = self.plate_src.resize((W, H), Image.BILINEAR).filter(ImageFilter.GaussianBlur(16))
        self.bg = ImageEnhance.Brightness(bg).enhance(0.42)
        self.beams = beams_layer()
        n = len(self.headlines)
        self.title = chip_layer("आजका शीर्ष समाचार", RED, WHITE, 66, padx=50)
        row_h = min(104, int((H - 330 - 110) / n))
        self.row_h, bar_h = row_h, row_h - 14
        self.rows = []
        for i, h in enumerate(self.headlines):
            pair = []
            for active in (False, True):
                L = Image.new("RGBA", (1560, bar_h), (0, 0, 0, 0))
                d = ImageDraw.Draw(L)
                d.rectangle((0, 0, 1560, bar_h), fill=(RED if active else NAVY) + (238,))
                d.rectangle((0, 0, bar_h, bar_h), fill=GOLD)
                d.text((bar_h / 2, bar_h / 2), str(i + 1).translate(DIG), font=R.font(int(bar_h * 0.6), "Bold"),
                       fill=NAVY, anchor="mm")
                f, lines, _ = R.fit(d, h, 1560 - bar_h - 60, bar_h, range(46, 29, -2), "Bold", 1.1, max_lines=1)
                d.text((bar_h + 30, bar_h / 2), lines[0], font=f, fill=WHITE, anchor="lm")
                pair.append(L)
            self.rows.append(pair)

    def frame(self, t):
        f = self.bg.copy()
        blit(f, self.beams, (-350 + int(t * 30), 0), 0.6)
        a = ease(t / 0.5)
        blit(f, self.title, (int(lerp(-self.title.width, 70, a)), 120), 1)
        for i, (pair, (s, e)) in enumerate(zip(self.rows, self.reveals)):
            p = ease((t - (s - 0.2)) / 0.45)
            if p <= 0:
                continue
            active = s <= t < e + GAP
            blit(f, pair[1 if active else 0], (int(lerp(W, 70, p)), 290 + i * self.row_h), p)
        self.chrome.apply(f, self.t0 + t)
        return fade(f, min(1.0, t / 0.3))


class Story(Scene):
    def __init__(self, dur, plates, headline, source, idx, total):
        super().__init__(dur)
        self.plates, self.headline, self.source, self.idx, self.total = plates, headline, source, idx, total

    def setup(self, t0, chrome):
        super().setup(t0, chrome)
        self.k = len(self.plates)
        self.xf = 0.7
        self.L = (self.dur + (self.k - 1) * self.xf) / self.k
        self.starts = [i * (self.L - self.xf) for i in range(self.k)]
        i = self.idx
        self.modes = [((i + j) % 2 == 0, (0.2, 0.8) if (i + j) % 3 else (0.8, 0.2), (0.35, 0.22)) for j in range(self.k)]
        L = Image.new("RGBA", (W, 250), (0, 0, 0, 0))
        d = ImageDraw.Draw(L)
        tag = f"समाचार {self.idx + 1}/{self.total}".translate(DIG)
        tw = int(d.textlength(tag, font=R.font(34))) + 60
        d.rectangle((70, 0, 70 + tw, 62), fill=RED)
        d.text((100, 31), tag, font=R.font(34), fill=WHITE, anchor="lm")
        d.rectangle((70, 62, W - 70, 222), fill=NAVY + (240,))
        d.rectangle((70, 62, 86, 222), fill=GOLD)
        fnt, lines, lh = R.fit(d, self.headline, W - 140 - 90, 150, range(72, 43, -2), "Bold", 1.3, max_lines=2)
        y = 62 + (160 - lh * len(lines)) / 2 + lh / 2 - 4
        for ln in lines:
            d.text((130, y), ln, font=fnt, fill=WHITE, anchor="lm")
            y += lh
        self.lower = L

    def _kb(self, i, t):
        zi, fx, fy = self.modes[i]
        return ken_burns(self.plates[i], min(1.0, max(0.0, (t - self.starts[i]) / self.L)), zi, fx, fy)

    def frame(self, t):
        i = max(j for j in range(self.k) if t >= self.starts[j] - 1e-9)
        f = self._kb(i, t)
        if i > 0 and t < self.starts[i] + self.xf:
            f = Image.blend(self._kb(i - 1, t), f, ease((t - self.starts[i]) / self.xf))
        self.chrome.apply(f, self.t0 + t)
        p = ease((t - 0.35) / 0.55)
        blit(f, self.lower, (int(-(1 - p) * W), H - TICK_H - 250 - 12), 1)
        return fade(f, min(1.0, t / 0.25))


class Outro(Scene):
    def __init__(self, dur):
        super().__init__(dur)

    def setup(self, t0, chrome):
        super().setup(t0, chrome)
        self.bg, self.beams, self.logo = brand_bg(), beams_layer(), logo_layer()
        self.thanks = text_layer("धन्यवाद", 190, GOLD)
        self.btn = Image.new("RGBA", (620, 150), (0, 0, 0, 0))
        d = ImageDraw.Draw(self.btn)
        d.rounded_rectangle((0, 0, 619, 149), radius=30, fill=RED)
        d.polygon([(70, 45), (70, 105), (122, 75)], fill=WHITE)
        d.text((380, 75), "सब्सक्राइब", font=R.font(66), fill=WHITE, anchor="mm")
        self.sub = text_layer("दिनहुँ ताजा समाचार  •  Daily Nepali News", 44, WHITE, "Medium")

    def frame(self, t):
        f = self.bg.copy()
        blit(f, self.beams, (-350 + int(t * 40), 0), 0.9)
        a = ease((t - 0.3) / 0.7)
        blit(f, self.thanks, ((W - self.thanks.width) // 2, int(120 + (1 - a) * 40)), a)
        a = ease((t - 0.8) / 0.7)
        lg = self.logo.resize((840, 231), Image.BICUBIC)
        blit(f, lg, ((W - 840) // 2, int(380 + (1 - a) * 40)), a)
        a = ease((t - 1.5) / 0.6)
        s = 1 + 0.045 * math.sin(t * 2 * math.pi * 1.1) * min(1, a)
        b = self.btn.resize((round(620 * s), round(150 * s)), Image.BICUBIC)
        blit(f, b, ((W - b.width) // 2, 700 + (150 - b.height) // 2), a)
        a = ease((t - 2.0) / 0.6)
        blit(f, self.sub, ((W - self.sub.width) // 2, 900), a)
        return fade(f, min(1.0, (self.dur - t) / 0.7)) if t > self.dur - 0.7 else f


# ------------------------------------------------------------------ rendering
def _render_scene(args):
    scene, t0, chrome_args, path = args
    scene.setup(t0, Chrome(*chrome_args))
    n = round(scene.dur * FPS)
    tmp = str(Path(path).with_suffix(".part.mp4"))
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
                          "-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS), "-an", tmp],
                         stdin=subprocess.PIPE)
    for i in range(n):
        fr = scene.frame(i / FPS)
        assert fr.size == (W, H), fr.size
        p.stdin.write(fr.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on {path}")
    os.replace(tmp, path)
    return path


def render_scenes(scenes, chrome_args, td):
    t, jobs = 0.0, []
    for i, sc in enumerate(scenes):
        jobs.append((sc, t, chrome_args, str(td / f"scene_{i:02d}.mp4")))
        t += sc.dur
    with ProcessPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 2))) as ex:
        paths = list(ex.map(_render_scene, jobs))
    lst = td / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in paths))
    out = td / "video.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)],
                   check=True)
    return out, t


def mix_audio(video, voices, total, outro_start, out):
    """voices: [(mp3, start_seconds)]. Music sits under the voice, swells at the open/close stings."""
    bed, sting = music.pick(), music.sting()
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-stream_loop", "-1", "-i", bed,
           "-i", sting, "-i", sting]
    for p, _ in voices:
        cmd += ["-i", str(p)]
    g = [f"[1:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total:.2f},"
         f"volume='0.11+0.30*(1-clip((t-{INTRO_S - 1.0})/1.0,0,1))+0.30*clip((t-{outro_start + 1.0})/1.0,0,1)':eval=frame[bed]",
         "[2:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.9[s1]",
         f"[3:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.85,adelay={int((total - 5.0) * 1000)}|{int((total - 5.0) * 1000)}[s2]"]
    names = ["[bed]", "[s1]", "[s2]"]
    for i, (_, st) in enumerate(voices):
        ms = int(st * 1000)
        g.append(f"[{4 + i}:a]aresample=44100,aformat=channel_layouts=stereo,volume=1.5,adelay={ms}|{ms}[v{i}]")
        names.append(f"[v{i}]")
    g.append(f"{''.join(names)}amix=inputs={len(names)}:normalize=0:duration=longest,"
             f"alimiter=limit=0.95,atrim=0:{total:.2f},afade=t=out:st={total - 1.2:.2f}:d=1.2[a]")
    filter_graph = ";".join(g)
    cmd += ["-filter_complex", filter_graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.2f}", "-movflags", "+faststart", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("audio mix failed:\n" + r.stderr[-1500:])


def _thumb_date_parts(date_full: str):
    parts = date_full.split()
    if "गते" in parts:
        gi = parts.index("गते")
        if gi >= 2 and gi + 1 < len(parts):
            return f"आज {parts[gi - 2]}", parts[gi - 1], f"गते {parts[gi + 1]}"
    day = parts[0].split("-")[0] if parts else ""
    wd = parts[-1] if len(parts) > 1 else ""
    return "आज", day, wd


def _fit_one_line(draw, text: str, max_w: int, sizes):
    text = " ".join(text.split())
    for sz in sizes:
        f = R.font(sz, "Bold")
        if draw.textlength(text, font=f) <= max_w:
            return f, text
    f = R.font(sizes[-1], "Bold")
    words = text.split()
    while len(words) > 1 and draw.textlength(" ".join(words) + "…", font=f) > max_w:
        words.pop()
    trimmed = " ".join(words) + ("…" if words and len(words) < len(text.split()) else "")
    while len(trimmed) > 1 and draw.textlength(trimmed, font=f) > max_w:
        trimmed = trimmed[:-2] + "…"
    return f, trimmed


def _thumb_captions(story: dict) -> tuple[str, str]:
    headline = " ".join((story.get("headline") or "").split())
    narr = " ".join((story.get("narration") or "").split())
    for prefix in longscript.CONNECT:
        if prefix and narr.startswith(prefix):
            narr = narr[len(prefix):].strip()
    words = headline.split()
    if len(headline) > 28 and len(words) >= 4:
        mid = len(headline) / 2
        best_i, best_d = 1, 1e9
        acc = 0
        for i in range(1, len(words)):
            acc += len(words[i - 1]) + (1 if i > 1 else 0)
            d = abs(acc - mid)
            if d < best_d:
                best_d, best_i = d, i
        return " ".join(words[:best_i]), " ".join(words[best_i:])
    sub = narr.split("।")[0].strip() if narr else ""
    if not sub:
        sub = "पूरा समाचार अपडेट"
    return headline, sub


def make_thumbnail(stories, date_full: str, out):
    """TV-style 3-panel news bulletin thumbnail: navy date header, 3 photo panels, count + मुख्य समाचार."""
    TW, TH = 1280, 720
    TOP_H, MID_H, CAP_H = 148, 412, 50
    MID_Y, BOT_Y = TOP_H, TOP_H + MID_H
    BOT_H, RED_W = TH - BOT_Y, 290
    TH_RED, TH_YEL = (226, 14, 24), (255, 236, 0)

    # 1) Top navy header with subtle vignette
    yy = np.linspace(-1, 1, TOP_H)[:, None, None]
    xx = np.linspace(-1, 1, TW)[None, :, None]
    navy_base = np.array([[[8, 30, 68]]], dtype=float)
    vig = 1.0 - 0.30 * np.clip(xx ** 2 * 0.5 + yy ** 2 * 0.9, 0, 1.4)
    im = Image.new("RGBA", (TW, TH), (0, 0, 0, 255))
    im.paste(Image.fromarray((navy_base * vig).astype("uint8")), (0, 0))
    d = ImageDraw.Draw(im)

    left_txt, day_txt, right_txt = _thumb_date_parts(date_full)
    for sz in range(106, 56, -2):
        hf = R.font(sz, "Bold")
        df = R.font(max(44, int(sz * (0.94 if len(day_txt) <= 2 else 0.78))), "Bold")
        diam = int(sz * 1.22)
        gap = max(14, int(sz * 0.15))
        lw, rw = d.textlength(left_txt, font=hf), d.textlength(right_txt, font=hf)
        total_w = lw + gap + diam + gap + rw
        if total_w <= TW - 44:
            break
    x0 = (TW - total_w) / 2
    cy = TOP_H // 2
    d.text((x0 + lw / 2 + 3, cy + 3), left_txt, font=hf, fill=(2, 8, 20), anchor="mm")
    d.text((x0 + lw / 2, cy - 2), left_txt, font=hf, fill=WHITE, anchor="mm")
    cx = x0 + lw + gap + diam / 2
    r = diam / 2
    d.ellipse((cx - r + 3, cy - r + 4, cx + r + 3, cy + r + 4), fill=(2, 8, 20))
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=TH_RED)
    d.text((cx, cy - 1), day_txt, font=df, fill=WHITE, anchor="mm")
    rx = cx + r + gap + rw / 2
    d.text((rx + 3, cy + 3), right_txt, font=hf, fill=(2, 8, 20), anchor="mm")
    d.text((rx, cy - 2), right_txt, font=hf, fill=WHITE, anchor="mm")

    # 2) Middle 3-panel story grid (top caption / middle photo of person / bottom caption)
    panels = list(stories[:3])
    while len(panels) < 3 and stories:
        # borrow extra image from first story if fewer than 3 stories exist
        base = dict(stories[len(panels) % len(stories)])
        imgs = stories[0].get("images") or []
        if len(imgs) > len(panels):
            base["images"] = [imgs[len(panels)]]
        panels.append(base)

    edges = [0, 426, 853, TW]
    div = 4
    for idx in range(3):
        px0 = edges[idx] + (div // 2 if idx > 0 else div)
        px1 = edges[idx + 1] - (div // 2 if idx < 2 else div)
        pw = px1 - px0
        st = panels[idx] if idx < len(panels) else {"headline": "", "narration": "", "images": []}
        top_cap, bot_cap = _thumb_captions(st)

        img_y0, img_y1 = MID_Y + CAP_H, BOT_Y - CAP_H
        img_h = img_y1 - img_y0
        imgs = st.get("images") or []
        if imgs:
            photo = R.cover(imgs[0], pw, img_h, 0.22)
            photo = ImageEnhance.Contrast(photo).enhance(1.06)
        else:
            photo = Image.new("RGB", (pw, img_h), (24, 32, 52))
        im.paste(photo, (px0, img_y0))

        d.rectangle((px0, MID_Y, px1, img_y0 - 2), fill=WHITE)
        d.rectangle((px0, img_y0 - 2, px1, img_y0), fill=(0, 0, 0))
        tf, t_txt = _fit_one_line(d, top_cap, pw - 14, range(35, 17, -1))
        d.text(((px0 + px1) / 2, MID_Y + (CAP_H - 2) / 2 - 1), t_txt, font=tf, fill=(12, 12, 12), anchor="mm")

        d.rectangle((px0, img_y1, px1, img_y1 + 2), fill=(0, 0, 0))
        d.rectangle((px0, img_y1 + 2, px1, BOT_Y), fill=WHITE)
        bf, b_txt = _fit_one_line(d, bot_cap, pw - 14, range(35, 17, -1))
        d.text(((px0 + px1) / 2, img_y1 + 2 + (CAP_H - 2) / 2 - 1), b_txt, font=bf, fill=(12, 12, 12), anchor="mm")

    for ex in edges:
        x_left = max(0, ex - div // 2) if 0 < ex < TW else (0 if ex == 0 else TW - div)
        d.rectangle((x_left, MID_Y, x_left + div, BOT_Y), fill=(0, 0, 0))
    d.rectangle((0, MID_Y, TW, MID_Y + 3), fill=(0, 0, 0))
    d.rectangle((0, BOT_Y - 3, TW, BOT_Y), fill=(0, 0, 0))

    # 3) Bottom banner: red news count box + yellow "मुख्य समाचार" bar
    d.rectangle((0, BOT_Y, RED_W, TH), fill=TH_RED)
    d.rectangle((RED_W, BOT_Y, TW, TH), fill=TH_YEL)
    d.rectangle((RED_W - 2, BOT_Y, RED_W + 2, TH), fill=(0, 0, 0))

    count_txt = str(max(1, len(stories))).translate(DIG)
    for sz in range(148, 68, -4):
        cf = R.font(sz, "Bold")
        if d.textlength(count_txt, font=cf) <= RED_W - 36:
            break
    d.text((RED_W / 2 + 5, BOT_Y + BOT_H / 2 - 4), count_txt, font=cf, fill=(110, 0, 12), anchor="mm")
    d.text((RED_W / 2, BOT_Y + BOT_H / 2 - 8), count_txt, font=cf, fill=WHITE, anchor="mm")

    main_txt = "मुख्य समाचार"
    for sz in range(132, 68, -4):
        mf = R.font(sz, "Bold")
        if d.textlength(main_txt, font=mf) <= (TW - RED_W) - 56:
            break
    ycx = RED_W + (TW - RED_W) / 2
    d.text((ycx, BOT_Y + BOT_H / 2 - 12), main_txt, font=mf, fill=(10, 10, 10), anchor="mm")

    im.convert("RGB").save(out, quality=92)
    return out


# ------------------------------------------------------------------ assembly of one bulletin
def produce(stories, out_path, td):
    """stories: [{headline, narration, source, images:[PIL], item}] (already ordered by importance).
    Only stories that have at least one image are rendered.
    Returns dict(path, total, chapters[(sec,title)], stories(used), thumb)."""
    td = Path(td)
    date_full, date_short = longscript.today_ne()
    stories = [s for s in stories if s.get("images")]
    if len(stories) < 2:
        raise RuntimeError("not enough stories with images")

    # 1) speech for every story (parallel) at 1x speed - drop stories whose voice fails
    def say(i):
        p = td / f"narr_{i}.mp3"
        return i, str(p), tts.synth(stories[i]["narration"], p, speed=1.0)
    with ThreadPoolExecutor(3) as ex:
        res = {}
        for fut in [ex.submit(say, i) for i in range(len(stories))]:
            try:
                i, p, d = fut.result()
                res[i] = (p, d)
            except Exception as e:
                log.warning("story voice failed: %s", e)
    stories = [dict(s, voice=res[i][0], vdur=res[i][1]) for i, s in enumerate(stories) if i in res]
    if len(stories) < 2:
        raise RuntimeError("not enough narrated stories")

    # 2) choose how many stories fit (at least LONG_MIN_STORIES when available, up to LONG_MAX_STORIES)
    outro_mp3 = td / "outro.mp3"
    outro_dur = tts.synth(longscript.outro_text(), outro_mp3, speed=1.0)
    out_dur = 0.5 + outro_dur + TAIL_S
    sel, total = [], INTRO_S + out_dur
    for s in stories:
        add = 0.5 + s["vdur"] + 0.7
        if len(sel) >= config.LONG_MAX_STORIES or (len(sel) >= config.LONG_MIN_STORIES and total + add > config.LONG_MAX_SECONDS):
            break
        sel.append(s)
        total += add

    # 3) timeline + scenes (Intro -> directly into main news Story scenes -> Outro)
    plates = [[make_plate(im) for im in s["images"][:3]] for s in sel]
    scenes = [Intro(date_full)]
    voices = []
    t = INTRO_S
    chapters = []
    for i, s in enumerate(sel):
        dur = 0.5 + s["vdur"] + 0.7
        sc = Story(dur, plates[i], s["headline"], s["source"], i, len(sel))
        scenes.append(sc)
        voices.append((s["voice"], t + 0.5))
        chapters.append((0 if i == 0 else t, s["headline"]))
        t += sc.dur
    outro_start = t
    chapters.append((t, "समापन | Sign-off"))
    scenes.append(Outro(out_dur))
    voices.append((str(outro_mp3), t + 0.5))
    t += scenes[-1].dur

    chrome_args = ([s["headline"] for s in sel], date_short)
    video, total = render_scenes(scenes, chrome_args, td)
    mix_audio(video, voices, total, outro_start, out_path)
    thumb = make_thumbnail(sel, date_full, str(Path(out_path).with_suffix(".jpg")))
    return {"path": out_path, "total": total, "chapters": chapters, "stories": sel, "thumb": thumb,
            "date_short": date_short, "date_full": date_full}


# ------------------------------------------------------------------ metadata
def _ts(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def build_meta(res, extras):
    sel = res["stories"]
    bs_en = longscript.today_bs_en()
    title = f"Today news 🔴 nepali news | aaja ka mukhya samachar, nepali samachar live | {bs_en}"
    hashtags = [h if h.startswith("#") else "#" + h for h in (extras.get("hashtags") or [])][:3]
    for h in ("#NepalNews", "#नेपालीसमाचार", "#NepalLatestNews"):
        if h not in hashtags and len(hashtags) < 3:
            hashtags.append(h)
    words = [w for s in sel for w in list(state.tokens(s["headline"]))[:3] if w not in seo.STOP and len(w) > 2]
    en_tags = [
        "today news", "nepali news", "aaja ka mukhya samachar", "nepali samachar live",
        "nepal news today", "nepali samachar", "live nepali news", "latest news nepal",
        "today breaking news", bs_en,
    ]
    keywords = list(dict.fromkeys(en_tags + (extras.get("keywords") or []) + words[:6]))[:14]
    intro = extras.get("description") or ("आजका मुख्य समाचार: " + "; ".join(s["headline"] for s in sel) + "।")
    chap = "\n".join(f"{_ts(t)} {name}" for t, name in res["chapters"])
    seo_block = (
        f"{title}\n\n"
        "news,today news,nepali samachar live, today nepali news,aaja ka mukhya samachar,aaj ka mukhya samachar,"
        "nepali,nepali today news,live news,nepali live news,news live nepal,news update nepal,todaynewslive,"
        "nepali news video,nepal news today,nepal news live today,today news,live nepali news,live news,"
        "nepali new news,new nepali,news nepal,today news live,news in nepali,latest news nepali,latest news,"
        "nepalnews today,nepali video,\n\n"
        "nepal samachar,samachar,aajako samachar,samachar live,samachar npl,khabar samachar,top samachar,"
        "main samachar,samachar nepal,\n"
        "nepali samachar,samchar nepal,latest samachar of nepal,mukhya samachar,todays samachar,live samachar nepal,"
        "today samachar of nepal,samacharnepali,samachar aajke,aajka samachar,subha samachar,aaj ka samachar,"
        "samachar aaj,aaj ka samachar,aajkanews,aaj ke news,samachar aaj ke,nepali samachar aaj ke,live samachar,"
        "taaja samachar,video samachar,samachar video,nepali news channel,aaj ka samachar taaja,\n\n"
        "news,news nepal,news today,news live,nepal news,new nepal nepalinews,news live nepal,news today nepal,\n"
        "News live today,latest news today,latest news,breaking news,today breaking news,\n\n"
        "aaja ka mukhya samachar,mukhya samachar aaja ka,mukhya samachar nepali,mukhya samachar nepal ko,"
        "taja samachar,samachar mukhya nepali,"
    )
    desc = (
        f"{seo_block}\n\n"
        f"{intro}\n\n⏱ अध्याय / Chapters\n{chap}\n\n"
        f"🔔 {config.CHANNEL_NAME_NE} ({config.CHANNEL_NAME}) – दिनहुँ ताजा समाचार बुलेटिन। सब्सक्राइब गर्नुहोस्।\n\n"
        "ℹ️ यो बुलेटिनमा एआई (कृत्रिम) आवाज प्रयोग गरिएको छ।\n\n"
        f"{' '.join(hashtags)}"
    )[:4900]
    tags = seo.fit_tags(en_tags + (extras.get("tags") or []) + keywords)
    return {"title": seo.scrub(title), "description": seo.scrub(desc), "tags": tags, "keywords": keywords}


# ------------------------------------------------------------------ the scheduled job
def _interleave(items):
    by, order = {}, []
    for i in items:
        by.setdefault(i.source, []).append(i)
    for k in by:
        by[k].sort(key=lambda i: -i.published)
    # round robin across outlets (no re-sort by hour: that let one outlet fill the bulletin)
    while any(by.values()):
        for k in list(by):
            if by[k]:
                order.append(by[k].pop(0))
    return order


def run(dry_run=False):
    state.purge()
    if not dry_run and state.uploads_last_24h() >= config.MAX_UPLOADS_PER_DAY:
        log.warning("daily upload cap reached - skipping long video")
        return None
    items = [i for i in sources.fetch_latest() if not state.is_seen(i.url, i.title, "long")]
    # trending priority: pick stories that have usable photos (at least LONG_MIN_STORIES when available)
    ranked = trending.rank(items, "long")
    cands, tried = [], 0
    groups = [st.items[:2] for st in ranked] if ranked else [[it] for it in _interleave(items)]
    for grp in groups:
        if len(cands) >= config.LONG_MAX_STORIES + 3 or tried >= 80:
            break
        for it in grp:
            if any(state.similar(it.title, c.title) for c in cands):
                break
            tried += 1
            try:
                sources.enrich(it)
                it.images = sources.download_images(it, want=3, min_side=520)
            except Exception:
                continue
            if it.images:
                cands.append(it)
                break
    log.info("long: %d candidate stories with photos", len(cands))
    if len(cands) < 2:
        log.warning("not enough fresh stories for a bulletin")
        return None
    stories, extras = longscript.write(cands)
    for s in stories:
        s["source"], s["images"] = s["item"].source, s["item"].images
        s["headline"], s["narration"] = seo.scrub(s["headline"]), seo.scrub(s["narration"])
    stories = [s for s in stories if s["images"]]
    if len(stories) < 2:
        log.warning("not enough stories with images")
        return None
    for k in ("title", "description"):
        if extras.get(k):
            extras[k] = seo.scrub(extras[k])
    out = config.OUTPUT_DIR / f"bulletin_{int(time.time())}.mp4"
    with tempfile.TemporaryDirectory() as td:
        res = produce(stories, out, td)
    meta = build_meta(res, extras)
    log.info("bulletin %.0fs, %d stories\n  %s", res["total"], len(res["stories"]), meta["title"])
    if dry_run:
        return out
    from . import uploader
    vid = uploader.upload(out, meta, kind="long")
    try:
        uploader.set_thumbnail(vid, res["thumb"])
    except Exception as e:
        log.warning("thumbnail not set (channel may need phone verification): %s", e)
    try:
        from . import facebook_uploader
        if facebook_uploader.enabled():
            facebook_uploader.upload(out, meta, kind="long")
    except Exception as e:
        log.warning("Facebook upload failed (YouTube upload already succeeded): %s", e)
    for s in res["stories"]:
        state.mark_seen(s["item"].url, s["item"].title, "long")
    state.record_upload(vid, "bulletin", "long", "", "", "bulletin")
    return vid
