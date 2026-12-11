"""Remembers which news was already used (SQLite, 2-day TTL, separate per video kind)."""
import hashlib
import re
import sqlite3
import time

from . import config

_DB = config.DATA_DIR / "state.db"
_TOKEN = re.compile(r"[\wऀ-ॿ]+", re.UNICODE)


def _conn():
    c = sqlite3.connect(_DB)
    cols = [r[1] for r in c.execute("PRAGMA table_info(seen)")]
    if cols and "kind" not in cols:  # migrate v1 -> v2
        c.execute("ALTER TABLE seen RENAME TO seen_old")
        c.execute("CREATE TABLE seen (key TEXT, kind TEXT, title TEXT, url TEXT, ts REAL, PRIMARY KEY(key, kind))")
        c.execute("INSERT INTO seen SELECT key,'short',title,url,ts FROM seen_old")
        c.execute("DROP TABLE seen_old")
    c.execute("CREATE TABLE IF NOT EXISTS seen (key TEXT, kind TEXT, title TEXT, url TEXT, ts REAL, PRIMARY KEY(key, kind))")
    ucols = [r[1] for r in c.execute("PRAGMA table_info(uploads)")]
    if ucols and "kind" not in ucols:
        c.execute("ALTER TABLE uploads ADD COLUMN kind TEXT DEFAULT 'short'")
    for col in ("source", "title", "category"):
        if ucols and col not in ucols:
            c.execute(f"ALTER TABLE uploads ADD COLUMN {col} TEXT DEFAULT ''")
    c.execute("CREATE TABLE IF NOT EXISTS uploads (video_id TEXT, url TEXT, ts REAL, kind TEXT DEFAULT 'short', "
              "source TEXT DEFAULT '', title TEXT DEFAULT '', category TEXT DEFAULT '')")
    return c


def tokens(title: str) -> set:
    return {t.lower() for t in _TOKEN.findall(title) if len(t) > 1}


def similar(a_title: str, b_title: str) -> bool:
    a, b = tokens(a_title), tokens(b_title)
    if not a or not b:
        return False
    inter = len(a & b)
    return inter >= 3 and inter / min(len(a), len(b)) >= config.TITLE_SIMILARITY


def _key(url: str) -> str:
    url = re.sub(r"[?#].*$", "", url.strip().lower()).rstrip("/")
    return hashlib.sha1(url.encode()).hexdigest()


def purge():
    """Forget everything older than the TTL (48 h)."""
    with _conn() as c:
        c.execute("DELETE FROM seen WHERE ts < ?", (time.time() - config.SEEN_TTL_HOURS * 3600,))


def is_seen(url: str, title: str, kind: str = "short") -> bool:
    """True if this URL, or a near-identical headline from another outlet, was used for this kind."""
    with _conn() as c:
        if c.execute("SELECT 1 FROM seen WHERE key=? AND kind=?", (_key(url), kind)).fetchone():
            return True
        return any(similar(title, t) for (t,) in c.execute("SELECT title FROM seen WHERE kind=?", (kind,)))


def mark_seen(url: str, title: str, kind: str = "short"):
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO seen VALUES (?,?,?,?,?)", (_key(url), kind, title, url, time.time()))


def record_upload(video_id: str, url: str, kind: str = "short", source: str = "", title: str = "",
                  category: str = ""):
    with _conn() as c:
        c.execute("INSERT INTO uploads (video_id, url, ts, kind, source, title, category) VALUES (?,?,?,?,?,?,?)",
                  (video_id, url, time.time(), kind, source, title, category))


def recent_uploads(hours: float = 72, kind: str = "short") -> list:
    """Newest first: [{title, category, source, ts}] - used to avoid repeating topics."""
    with _conn() as c:
        rows = c.execute("SELECT title, category, source, ts FROM uploads WHERE ts > ? AND kind=? ORDER BY ts DESC",
                         (time.time() - hours * 3600, kind)).fetchall()
    return [{"title": t or "", "category": cat or "", "source": s or "", "ts": ts} for t, cat, s, ts in rows]


def source_usage(hours: float = 24, kind: str = "short") -> dict:
    """{outlet: (uploads in the window, last upload ts)} - used to rotate outlets."""
    with _conn() as c:
        rows = c.execute("SELECT source, COUNT(*), MAX(ts) FROM uploads WHERE ts > ? AND kind=? AND source != '' "
                         "GROUP BY source", (time.time() - hours * 3600, kind)).fetchall()
    return {s: (n, ts) for s, n, ts in rows}


def uploads_last_24h() -> int:
    with _conn() as c:
        return c.execute("SELECT COUNT(*) FROM uploads WHERE ts > ?", (time.time() - 86400,)).fetchone()[0]
