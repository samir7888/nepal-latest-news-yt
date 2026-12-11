"""YouTube Data API v3 upload (resumable)."""
import logging

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from . import config

log = logging.getLogger("upload")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def authorize():
    """One-time interactive login (run on a machine with a browser). Saves data/token.json."""
    flow = InstalledAppFlow.from_client_secrets_file(str(config.CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    config.TOKEN_FILE.write_text(creds.to_json())
    print("Saved", config.TOKEN_FILE)


def _service():
    creds = Credentials.from_authorized_user_file(str(config.TOKEN_FILE), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        config.TOKEN_FILE.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload(path, meta, kind="short") -> str:
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"],
            "tags": meta["tags"],
            "categoryId": "25",  # News & Politics
            "defaultLanguage": "ne",
            "defaultAudioLanguage": "ne",
        },
        "status": {"privacyStatus": config.PRIVACY, "selfDeclaredMadeForKids": False,
                   "embeddable": True, "publicStats": True},
    }
    req = _service().videos().insert(part="snippet,status", body=body,
                                     media_body=MediaFileUpload(str(path), mimetype="video/mp4",
                                                                chunksize=-1, resumable=True))
    try:
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
    except HttpError as e:
        raise RuntimeError(f"YouTube upload failed: {e}") from e
    log.info("uploaded https://youtube.com/%s%s", "shorts/" if kind == "short" else "watch?v=", resp["id"])
    return resp["id"]


def set_thumbnail(video_id, image_path):
    """Custom thumbnail (long videos). Needs a phone-verified channel; caller treats failure as non-fatal."""
    _service().thumbnails().set(videoId=video_id,
                                media_body=MediaFileUpload(str(image_path), mimetype="image/jpeg")).execute()
