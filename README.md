# Nepali News → YouTube + Facebook Page (Shorts at peak times + twice-daily bulletin)

Layout copied from your reference: **top photo → red headline bar → white text card (dark text) →
scrolling "SUBSCRIBE" ticker → bottom photo → footer (handle + source credit)**, 1080×1920,
background news music, slow zoom on both photos, Nepali (Bikram Sambat) date chip.

## Two products, Nepal-time schedule
| Job | When (NPT) | What |
|---|---|---|
| **Short** (`--kind short`) | 07:00, 11:00, 14:00, 17:00, 22:00 | One story: 2 photos + text card + music (layout from your reference) |
| **Bulletin** (`--kind long`) | 08:00, 20:00 | 2-3 min TV-style bulletin of the day's top stories with a Nepali anchor voice |

Change times with `SHORT_TIMES=` / `LONG_TIMES=` in `.env`. Run everything with `python main.py schedule` (one always-on process),
or use `crontab.example` / `.github/workflows/shorts.yml`.

### Short cycle
1. Pull latest items from ~11 Nepali outlets' RSS (edit `SOURCES` in `src/config.py`).
2. Skip anything already used (same URL **or** same story from another outlet). Memory = `data/state.db`, entries expire after **48 h**.
3. Download 2 distinct photos, Gemini writes the Nepali card text + SEO (title, description, tags, keywords), render, upload.

### Bulletin (long form)
1. Collect at least 10 fresh stories that have photos (up to 12, kept separate from the Shorts memory, so a story can appear in both, never twice in bulletins within 48 h).
2. Gemini writes an anchor script (headline + 38-50 word narration per story, from article facts only); fallback = article text.
3. Nepali voice (Microsoft Edge male neural voice `ne-NP-SagarNeural`; falls back to Google gTTS) reads each story directly at 1x speed, followed by the sign-off.
4. Picture: animated logo sting -> per story: 1-3 photos with slow zoom/pan + crossfade, lower-third headline, source chip, scrolling "ताजा अपडेट" ticker, channel bug, date -> "धन्यवाद" + animated subscribe card. News-bed music ducks under the voice and swells on the opening/closing sting.
5. Upload with a generated thumbnail, chapter timestamps, source links for every story, tags, keywords, hashtags, and an AI-voice disclosure line.
Length auto-fits up to ~5 min (keeping at least 10 stories with images when available).

## Setup
```bash
sudo apt install ffmpeg libraqm0      # libraqm = correct Devanagari shaping
pip install -r requirements.txt
cp .env.example .env                  # set GEMINI_API_KEY (free at aistudio.google.com/apikey)
python main.py demo                   # offline test -> output/demo.mp4
```
**YouTube:** Google Cloud Console → new project → enable *YouTube Data API v3* → OAuth client ID
(type *Desktop*) → save as `data/client_secret.json` → `python main.py auth` (browser login once).

**Facebook (optional):** create a Meta app + Page access token with permission to publish videos to your Page, then set `FB_APP_ID` and `FB_PAGE_ACCESS_TOKEN` (and optionally `FB_PAGE_ID`). When configured, each rendered video is uploaded to YouTube and then to the Facebook Page. For GitHub Actions, add `FB_APP_ID` and `FB_PAGE_ACCESS_TOKEN` as repository secrets.

```bash
python main.py demo-long                  # offline test bulletin (placeholder hum instead of speech)
python main.py run --kind short --dry-run # real news, renders only, nothing uploaded or marked used
python main.py run --kind long  --dry-run
python main.py schedule                   # go live on the Nepal-time schedule
```

## Customize
- **Music:** put royalty-free `.mp3` in `assets/music/` (random pick). Empty = a generated placeholder beat.
- **Voice-over:** `VOICEOVER=true` (default) reads the white-card summary text in Shorts at 1.2x speed using `TTS_VOICE` (defaults to the active Nepali voice `ne-NP-SagarNeural`, with gTTS fallback); music ducks under it.
- **Bulletin narration:** Nepali Edge male neural speech (`LONG_VOICE`, default `ne-NP-SagarNeural`) reads each story directly at 1x speed; Google TTS fallback matches. Scene timing follows the generated speech duration.
- **Font:** Google Fonts Mukta is used by default. Set `FONT_FAMILY` to `Hind`, `Noto Sans Devanagari`, or `Poppins` in `.env` to switch. Google Fonts files and OFL licenses are bundled in `assets/fonts/`.
- Colors/positions: constants at the top of `src/render.py`.

## Things to know before going live
- **API quota:** `videos.insert` costs 1,600 units; default 10,000/day ⇒ **6 uploads/day**. Your plan is 5 Shorts + 2 bulletins = **7/day (11,200 units)**, so request a quota extension (Google Cloud Console → YouTube Data API → Quotas → request increase) or drop one slot (e.g. `SHORT_TIMES=07:00,11:00,14:00,17:00`). `MAX_UPLOADS_PER_DAY` (default 7) is the bot-side cap; when the real quota is exhausted YouTube rejects the upload and the bot logs it and carries on.
- **Voice:** Nepali TTS needs internet (Edge voice / gTTS). Cloud runners (GitHub Actions) are sometimes blocked by Microsoft and fall back to gTTS, which sounds more robotic - a home PC or small VPS running `main.py schedule` gives the best voice. I could not test real speech from my build sandbox (offline test uses a placeholder hum), so listen to the first `--kind long --dry-run` before going live.
- **Thumbnails** need a phone-verified YouTube channel; otherwise the upload still works and a warning is logged.
- **Unverified API projects:** videos uploaded by a not-yet-audited API project are forced to *private*. Submit the YouTube API compliance audit, or publish manually until approved.
- **Rights:** outlets' photos and text are copyrighted. Description credits and links the source, but get permission (or use outlets' reuse-friendly feeds / your own images) to avoid strikes. Don't reuse commercial music.
- **Sites change:** I couldn't reach the Nepali sites from my build sandbox, so feed URLs and image scraping are untested live. Run `--dry-run` first and fix/replace any source that logs a warning.

## Trending priority

Every run ranks all fetched news by how likely it is to trend in Nepal right now (`src/trending.py`):

1. **Same event, many outlets** – articles about one event are grouped; the more outlets carry it, the higher it scores.
2. **Score (0–100)** = coverage + recency + public interest (prices, disasters, politics, crime, cricket/football, jobs abroad, exams, weather …; routine meetings/ceremonies score low) blended 50/50 with a **Gemini trending score** for Nepal's current situation (structured JSON output; without `GEMINI_API_KEY` the keyword score is used alone).
3. **No repeats** – a story similar to any video published in the last 72 h is skipped; Gemini also flags "same topic as a recent video" (−50); the same category as the last video gets −30 (−15 if in the last 3) so topics vary; heavily used outlets get a small penalty.

The run log prints the top 8 with their score breakdown, and `data/trending_last.json` keeps the full ranking.
Knob: `TREND_REPEAT_WINDOW_H` (default 72).
