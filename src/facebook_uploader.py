"""Facebook Page video upload (Graph API, resumable)."""
import logging
import os

import requests

from . import config

log = logging.getLogger("facebook")
GRAPH = "https://graph-video.facebook.com/v21.0"
GRAPH_API = "https://graph.facebook.com/v21.0"


def enabled():
    return bool(config.FB_PAGE_ACCESS_TOKEN)


def check_token():
    """Return (ok, message) for the configured Page token."""
    if not enabled():
        return False, "FB_PAGE_ACCESS_TOKEN is not set"
    try:
        r = requests.get(
            f"{GRAPH_API}/me",
            params={"access_token": config.FB_PAGE_ACCESS_TOKEN, "fields": "id,name"},
            timeout=config.HTTP_TIMEOUT,
        )
        data = r.json()
    except Exception as e:
        return False, f"Token check request failed: {e}"
    err = (data or {}).get("error") or {}
    if err:
        msg = err.get("message", "unknown error")
        code = err.get("code")
        sub = err.get("error_subcode")
        hint = ""
        if code == 190:
            hint = " Generate a new Page access token and update FB_PAGE_ACCESS_TOKEN in .env (and GitHub secrets if used), then restart the bot."
        return False, f"Facebook token invalid (code={code} subcode={sub}): {msg}.{hint}"
    name = data.get("name") or data.get("id") or "unknown"
    return True, f"Token OK for Page: {name} ({data.get('id', '?')})"


def _page_id():
    if config.FB_PAGE_ID:
        return config.FB_PAGE_ID
    r = requests.get(
        f"{GRAPH_API}/me",
        params={"access_token": config.FB_PAGE_ACCESS_TOKEN, "fields": "id,name"},
        timeout=config.HTTP_TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    pid = data.get("id")
    if not pid:
        raise RuntimeError(f"Could not resolve Facebook page id: {data}")
    log.info("facebook page: %s (%s)", data.get("name", "?"), pid)
    return pid


def _post(url, data, files=None):
    r = requests.post(url, data=data, files=files, timeout=max(config.HTTP_TIMEOUT, 120))
    if not r.ok:
        # Avoid leaking the access token in logs; Facebook error bodies don't include it.
        body = r.text[:500]
        hint = ""
        try:
            err = (r.json() or {}).get("error") or {}
            if err.get("code") == 190:
                hint = (" (Facebook access token expired/invalid. Generate a new Page access token and update "
                        "FB_PAGE_ACCESS_TOKEN in .env / GitHub secrets, then restart the bot.)")
        except Exception:
            pass
        raise RuntimeError(f"Facebook API {r.status_code}: {body}{hint}")
    return r.json()


def upload(path, meta, kind="short") -> str:
    """Upload a video to the configured Facebook Page. Returns the Facebook video id."""
    if not enabled():
        raise RuntimeError("Facebook upload not configured (set FB_PAGE_ACCESS_TOKEN)")
    page_id = _page_id()
    size = os.path.getsize(path)
    url = f"{GRAPH}/{page_id}/videos"

    # 1) start
    start = _post(url, {
        "upload_phase": "start",
        "file_size": str(size),
        "access_token": config.FB_PAGE_ACCESS_TOKEN,
    })
    session = start["upload_session_id"]
    video_id = start.get("video_id")

    # 2) transfer (follow offsets; chunked for safety)
    start_offset = int(start.get("start_offset", 0))
    end_offset = int(start.get("end_offset", 0))
    with open(path, "rb") as f:
        while start_offset < end_offset:
            f.seek(start_offset)
            chunk = f.read(end_offset - start_offset)
            if not chunk:
                break
            transfer = _post(url, {
                "upload_phase": "transfer",
                "upload_session_id": session,
                "start_offset": str(start_offset),
                "access_token": config.FB_PAGE_ACCESS_TOKEN,
            }, files={"video_file_chunk": ("video.mp4", chunk, "video/mp4")})
            new_start = int(transfer.get("start_offset", start_offset))
            new_end = int(transfer.get("end_offset", end_offset))
            if new_start == start_offset and new_end == end_offset:
                raise RuntimeError(f"Facebook upload stalled at offset {start_offset}")
            start_offset, end_offset = new_start, new_end

    # 3) finish
    title = (meta.get("title") or "")[:255]
    description = meta.get("description") or title
    finish = _post(url, {
        "upload_phase": "finish",
        "upload_session_id": session,
        "access_token": config.FB_PAGE_ACCESS_TOKEN,
        "title": title,
        "description": description,
        "published": "true",
    })
    if not finish.get("success", True):
        raise RuntimeError(f"Facebook upload did not complete: {finish}")

    vid = video_id or finish.get("video_id") or session
    log.info("uploaded to Facebook page %s: video %s (%s)", page_id, vid, kind)
    return str(vid)
