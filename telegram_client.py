"""Telegram Bot API wrapper."""
from __future__ import annotations

import html
import logging
import re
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


# ------------------------------------------------------------------ formatting
_TOKEN = "\x00{}\x00"


def to_html(text: str) -> str:
    """Convert the Markdown that Gemini and this app write into Telegram HTML.

    Telegram's own Markdown mode breaks on unmatched brackets/underscores (course names like
    B22_LAFA_Autumn_2026, URLs with parentheses), so everything is sent as HTML instead.
    """
    keep: list[str] = []

    def stash(fragment: str) -> str:
        keep.append(fragment)
        return _TOKEN.format(len(keep) - 1)

    # Code first, so nothing inside it gets formatted.
    text = re.sub(r"```(?:\w+)?\n?(.*?)```", lambda m: stash(f"<pre>{html.escape(m.group(1).strip())}</pre>"),
                  text, flags=re.S)
    text = re.sub(r"`([^`\n]+)`", lambda m: stash(f"<code>{html.escape(m.group(1))}</code>"), text)
    # Links: [label](url), allowing one level of parentheses inside the URL.
    text = re.sub(r"\[([^\]\n]+)\]\((https?://(?:[^()\s]|\([^()\s]*\))+)\)",
                  lambda m: stash(f'<a href="{html.escape(m.group(2), quote=True)}">{html.escape(m.group(1))}</a>'),
                  text)
    text = re.sub(r"https?://\S+", lambda m: stash(html.escape(m.group(0))), text)  # leave bare URLs untouched

    lines = []
    for line in text.splitlines():
        line = line.strip()
        line = re.sub(r"^#{1,6}\s+(.+)$", r"**\1**", line)
        line = re.sub(r"^[-*+]\s+", "• ", line)
        lines.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<u>\1</u>", text)
    text = re.sub(r"(?<![\w_])_(?![\s_])(.+?)(?<![\s_])_(?![\w_])", r"<i>\1</i>", text)
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], text)


def _plain(html_text: str) -> str:
    """Last-resort plain text if Telegram still rejects the HTML."""
    return html.unescape(re.sub(r"<[^>]+>", "", html_text))


def keyboard(rows: list[list[tuple[str, str]]]) -> dict:
    """Inline keyboard from rows of (label, target). Targets starting with http are links, else callback data."""
    return {"inline_keyboard": [[
        {"text": label, "url": t} if t.startswith("http") else {"text": label, "callback_data": t[:64]}
        for label, t in row] for row in rows]}


def send_text(text: str, reply_to: int | None = None, chat_id: str | None = None,
              buttons: list[list[tuple[str, str]]] | None = None) -> list[int]:
    """Send (chunked) Markdown text as Telegram HTML, falling back to plain text if it's rejected."""
    ids = []
    chunks = _chunks(text, MAX_TEXT - 300)  # leave room for the HTML tags added by to_html
    for i, chunk in enumerate(chunks):
        payload = {"chat_id": chat_id or config.TELEGRAM_CHAT_ID, "text": to_html(chunk),
                   "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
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
            payload["text"] = _plain(payload["text"])
            res = _call("sendMessage", json=payload)
        ids.append(res["message_id"])
    return ids


def edit_text(message_id: int, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> None:
    payload = {"chat_id": config.TELEGRAM_CHAT_ID, "message_id": message_id, "text": to_html(text),
               "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
    if buttons:
        payload["reply_markup"] = keyboard(buttons)
    try:
        _call("editMessageText", json=payload)
    except RuntimeError as e:
        if "not modified" in str(e).lower():
            return
        payload.pop("parse_mode")
        payload["text"] = _plain(payload["text"])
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
    import help_bot

    _call("setMyCommands", json={"commands": [
        {"command": c, "description": d} for c, d in help_bot.COMMANDS]})
