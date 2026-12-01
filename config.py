"""Central configuration loaded from environment variables (.env locally, Render env in prod)."""
import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _get(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


# Only GEMINI_API_KEY is used. Drop stale GOOGLE_API_KEY so google-genai never picks it up instead.
os.environ.pop("GOOGLE_API_KEY", None)

TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _get("TELEGRAM_CHAT_ID")
TELEGRAM_WEBHOOK_SECRET = _get("TELEGRAM_WEBHOOK_SECRET")
CRON_SECRET = _get("CRON_SECRET")

NOTION_TOKEN = _get("NOTION_TOKEN")
NOTION_DATABASE_ID = _get("NOTION_DATABASE_ID")

GEMINI_API_KEY = _get("GEMINI_API_KEY")
GEMINI_MODEL = _get("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_FALLBACK_MODELS = [m.strip() for m in _get("GEMINI_FALLBACK_MODEL", "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",") if m.strip()]


def _models(value: str) -> list[str]:
    return list(dict.fromkeys(m.strip() for m in value.split(",") if m.strip()))


# Solving assignments: best quality first (Hydrogen), then the usual chain.
GEMINI_SOLVE_MODELS = _models(_get("GEMINI_SOLVE_MODELS") or ",".join(["gemini-4-hydrogen", GEMINI_MODEL,
                                                                        *GEMINI_FALLBACK_MODELS]))
# Chat and /help: fastest models first, so replies come back in about a second.
GEMINI_CHAT_MODELS = _models(_get("GEMINI_CHAT_MODELS") or
                             "gemini-3.5-flash-lite,gemini-3.1-flash-lite," + ",".join([GEMINI_MODEL,
                                                                                        *GEMINI_FALLBACK_MODELS]))

MAX_REVIEW_ROUNDS = int(_get("MAX_REVIEW_ROUNDS", "4") or 4)

DATABASE_URL = _get("DATABASE_URL")
GOOGLE_TOKEN_JSON = _get("GOOGLE_TOKEN_JSON")
BACKFILL_DAYS = int(_get("BACKFILL_DAYS", "0") or 0)

PUBLIC_URL = _get("PUBLIC_URL") or _get("RENDER_EXTERNAL_URL")

TMP_DIR = Path(_get("TMP_DIR") or tempfile.gettempdir())
DOWNLOAD_DIR = TMP_DIR / "downloads"
SOLUTION_DIR = TMP_DIR / "solutions"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
SOLUTION_DIR.mkdir(parents=True, exist_ok=True)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
    "https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",  # upload /turnin files (only files the app creates)
]
TURNIN_FOLDER = "Olivander turn-ins"


def is_authorized_chat(chat_id) -> bool:
    """Only the owner's Telegram chat may talk to the bot."""
    return bool(TELEGRAM_CHAT_ID) and str(chat_id) == TELEGRAM_CHAT_ID
