"""Telegram Bot API wrapper."""
from __future__ import annotations

import logging
from pathlib import Path

import httpx

import config
import database

log = logging.getLogger("telegram")

API = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"
FILE_API = f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}"
MAX_TEXT = 4000


def _call(method: str, **kwargs) -> dict:
    with httpx.Client(timeout=120) as c:
        r = c.post(f"{API}/{method}", **kwargs)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
    return data["result"]


def _chunks(text: str, size: int = MAX_TEXT) -> list[str]:
    out = []
    while text:
        if len(text) <= size:
            out.append(text); break
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > size // 2 else size
        out.append(text[:cut]); text = text[cut:].lstrip("\n")
    return out or [""]


def keyboard(rows: list[list[tuple[str, str]]]) -> dict:
    """Inline keyboard from rows of (label, target). Targets starting with http are links, else callback data."""
    return {"inline_keyboard": [[
        {"text": label, "url": t} if t.startswith("http") else {"text": label, "callback_data": t[:64]}
        for label, t in row] for row in rows]}


def send_text(text: str, reply_to: int | None = None, chat_id: str | None = None,
              buttons: list[list[tuple[str, str]]] | None = None) -> list[int]:
    """Send (chunked) Markdown text, falling back to plain text if Telegram rejects the markup."""
    ids = []
    chunks = _chunks(text)
    for i, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id or config.TELEGRAM_CHAT_ID, "text": chunk,
                   "parse_mode": "Markdown", "link_preview_options": {"is_disabled": True}}
        if reply_to and i == 0:
            payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        if buttons and i == len(chunks) - 1:
            payload["reply_markup"] = keyboard(buttons)
        try:
            res = _call("sendMessage", json=payload)
        except RuntimeError as e:
            if "parse" not in str(e).lower() and "entit" not in str(e).lower():
                raise
            payload.pop("parse_mode")
            res = _call("sendMessage", json=payload)
        ids.append(res["message_id"])
    return ids


def edit_text(message_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None:
    payload = {"chat_id": config.TELEGRAM_CHAT_ID, "message_id": message_id, "text": text,
               "parse_mode": "Markdown", "link_preview_options": {"is_disabled": True}}
    if buttons:
        payload["reply_markup"] = keyboard(buttons)
    try:
        _call("editMessageText", json=payload)
    except RuntimeError as e:
        if "not modified" in str(e).lower():
            return
        payload.pop("parse_mode")
        _call("editMessageText", json=payload)


def answer_callback(callback_id: str, text: str = "") -> None:
    try:
        _call("answerCallbackQuery", json={"callback_query_id": callback_id, "text": text[:200]})
    except Exception:  # noqa: BLE001
        pass


def send_chat_action(action: str = "typing") -> None:
    try:
        _call("sendChatAction", json={"chat_id": config.TELEGRAM_CHAT_ID, "action": action})
    except Exception:  # noqa: BLE001
        pass


def send_pdf(path: Path, caption: str = "", item: dict | None = None, reply_to: int | None = None) -> int:
    data = {"chat_id": config.TELEGRAM_CHAT_ID, "caption": caption[:1024]}
    if reply_to:
        data["reply_to_message_id"] = str(reply_to)
    with open(path, "rb") as fh:
        res = _call("sendDocument", data=data, files={"document": (path.name, fh, "application/pdf")})
    mid = res["message_id"]
    if item:
        database.map_message(mid, item["item_id"], item.get("course_name", ""), item.get("title", ""))
    return mid


def download_file(file_id: str, dest_dir: Path | None = None) -> Path:
    info = _call("getFile", json={"file_id": file_id})
    dest_dir = dest_dir or config.DOWNLOAD_DIR
    name = Path(info["file_path"]).name
    path = dest_dir / f"tg_{file_id[-12:]}_{name}"
    with httpx.Client(timeout=300) as c:
        r = c.get(f"{FILE_API}/{info['file_path']}")
        r.raise_for_status()
        path.write_bytes(r.content)
    return path


def set_webhook(url: str) -> dict:
    return _call("setWebhook", json={"url": url, "secret_token": config.TELEGRAM_WEBHOOK_SECRET,
                                     "allowed_updates": ["message", "callback_query"], "drop_pending_updates": True})


def set_commands() -> None:
    _call("setMyCommands", json={"commands": [
        {"command": "pending", "description": "Assignments not yet submitted"},
        {"command": "details", "description": "Full details of an assignment: /details <name>"},
        {"command": "done", "description": "Mark assignment submitted: /done <name>"},
        {"command": "poll", "description": "Check Google Classroom now"},
        {"command": "turnin", "description": "Upload a file for an assignment: /turnin <name>"},
    ]})
