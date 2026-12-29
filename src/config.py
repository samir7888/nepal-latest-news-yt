"""Central configuration. Every value can be overridden with an environment
variable or a line in a `.env` file in the project root."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.split(" #", 1)[0].strip()
            os.environ.setdefault(k.strip(), v.strip('"').strip("'"))


_load_dotenv()


def _b(name, default):
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes", "on")


DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
ASSETS = ROOT / "assets"
DATA_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

# ---- news sources -----------------------------------------------------------
# RSS endpoints. If one is dead the bot tries to auto-discover the feed from the
# homepage; if that fails it just skips that source and logs a warning.
# Add / remove freely: (display name, feed url, homepage url)
SOURCES = [
    ("Onlinekhabar", "https://www.onlinekhabar.com/feed", "https://www.onlinekhabar.com"),
    ("Setopati", "https://www.setopati.com/feed", "https://www.setopati.com"),
    ("Ratopati", "https://www.ratopati.com/feed", "https://www.ratopati.com"),
    ("eKantipur", "https://ekantipur.com/rss", "https://ekantipur.com"),
    ("Khabarhub", "https://khabarhub.com/feed/", "https://khabarhub.com"),
    ("Ujyaalo Online", "https://ujyaaloonline.com/feed", "https://ujyaaloonline.com"),
    ("Annapurna Post", "https://annapurnapost.com/rss", "https://annapurnapost.com"),
    ("Nagarik News", "https://nagariknews.nagariknetwork.com/rss", "https://nagariknews.nagariknetwork.com"),
    ("Gorkhapatra", "https://gorkhapatraonline.com/rss", "https://gorkhapatraonline.com"),
    ("Rajdhani", "https://rajdhanidaily.com/feed", "https://rajdhanidaily.com"),
    ("BBC Nepali", "https://feeds.bbci.co.uk/nepali/rss.xml", "https://www.bbc.com/nepali"),
]

MAX_ITEM_AGE_HOURS = float(os.environ.get("MAX_ITEM_AGE_HOURS", 18))
SEEN_TTL_HOURS = float(os.environ.get("SEEN_TTL_HOURS", 48))       # "ttl for 2 day"
TITLE_SIMILARITY = float(os.environ.get("TITLE_SIMILARITY", 0.55))  # same story, other outlet
HTTP_TIMEOUT = 20
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")

# ---- video ------------------------------------------------------------------
W, H = 1080, 1920
FPS = 30
CHANNEL_HANDLE = os.environ.get("CHANNEL_HANDLE", "Nepal Latest News")
CHANNEL_TAG = os.environ.get("CHANNEL_TAG", "News Shorts")
MIN_SECONDS, MAX_SECONDS = 14, 40
MUSIC_VOLUME = float(os.environ.get("MUSIC_VOLUME", 0.35))
VOICEOVER = _b("VOICEOVER", True)   # Nepali TTS (edge-tts -> gTTS fallback) reading the white-card summary
TTS_VOICE = os.environ.get("TTS_VOICE") or os.environ.get("LONG_VOICE", "ne-NP-SagarNeural")
FONT_FAMILY = os.environ.get("FONT_FAMILY", "Mukta").strip()

# ---- SEO / AI ---------------------------------------------------------------
# Free Gemini key: https://aistudio.google.com/apikey  (no billing needed)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
# tried in order; if one is rate-limited/retired the next is used. Override with GEMINI_MODELS=a,b
GEMINI_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_MODELS", "gemini-flash-latest,gemini-2.5-flash,gemini-2.5-flash-lite").split(",") if m.strip()]

# ---- YouTube ----------------------------------------------------------------
CLIENT_SECRET = Path(os.environ.get("YT_CLIENT_SECRET", DATA_DIR / "client_secret.json"))
TOKEN_FILE = Path(os.environ.get("YT_TOKEN", DATA_DIR / "token.json"))
PRIVACY = os.environ.get("YT_PRIVACY", "public")  # public | unlisted | private
# videos.insert costs 1,600 quota units; default project quota is 10,000/day => 6 uploads.
MAX_UPLOADS_PER_DAY = int(os.environ.get("MAX_UPLOADS_PER_DAY", 7))  # 5 shorts + 2 long

# ---- Facebook Page -----------------------------------------------------------
# Permanent Page access token (Graph API). App ID is stored for reference/config.
FB_APP_ID = os.environ.get("FB_APP_ID", "")
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")  # optional; resolved from token (/me) when empty
FB_PAGE_ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN") or os.environ.get("FB_PAGE_TOKEN", "")

# ---- schedule (Nepal time) ---------------------------------------------------
TZ = "Asia/Kathmandu"
SHORT_TIMES = [t.strip() for t in os.environ.get("SHORT_TIMES", "07:00,11:00,14:00,17:00,22:00").split(",")]
LONG_TIMES = [t.strip() for t in os.environ.get("LONG_TIMES", "08:00,20:00").split(",")]

# ---- long-form bulletin -------------------------------------------------------
CHANNEL_NAME = os.environ.get("CHANNEL_NAME", "Nepal Latest News")
CHANNEL_NAME_NE = os.environ.get("CHANNEL_NAME_NE", "नेपाल लेटेस्ट न्युज")
LW, LH = 1920, 1080
LONG_MAX_SECONDS = float(os.environ.get("LONG_MAX_SECONDS", 300))   # target ~3-5 minutes (10+ stories)
LONG_MIN_STORIES, LONG_MAX_STORIES = 10, 12
LONG_VOICE = os.environ.get("LONG_VOICE", "ne-NP-SagarNeural")     # male anchor; ne-NP-HemkalaNeural = female
TTS_BACKEND = os.environ.get("TTS_BACKEND", "auto")                 # auto | edge | gtts | fake(test)
