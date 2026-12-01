"""Olivander — KIIT Classroom Assistant. FastAPI entrypoint."""
from __future__ import annotations

import hmac
import json
import logging

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

import classroom_service
import config
import database
import help_bot
import notion_service
import pipeline
import search_agent
import telegram_client
import textfmt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")
# httpx logs full request URLs, which include the Telegram bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(title="Olivander — KIIT Classroom Assistant")



@app.on_event("startup")
def _startup() -> None:
    database.init_db()
    try:
        notion_service.ensure_schema()
    except Exception as e:  # noqa: BLE001
        log.error("Notion schema check failed: %s", e)


def _check(secret: str, expected: str) -> None:
    if not expected or not hmac.compare_digest(secret or "", expected):
        raise HTTPException(status_code=401, detail="unauthorized")


@app.api_route("/ping", methods=["GET", "HEAD"])
def ping():
    """Keep-awake target: answers without touching the database, so Neon can keep sleeping."""
    return {"ok": True}


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    return {"ok": True, "last_poll": database.get_state("last_poll")}


@app.api_route("/cron/poll", methods=["GET", "HEAD"])
def cron_poll(background: BackgroundTasks, secret: str = Query("")):
    _check(secret, config.CRON_SECRET)
    background.add_task(_safe_poll)
    return JSONResponse({"accepted": True}, status_code=202)


def _safe_poll() -> None:
    try:
        pipeline.poll()
    except Exception as e:  # noqa: BLE001
        log.exception("Poll failed: %s", e)


@app.get("/admin/set-webhook")
def admin_set_webhook(secret: str = Query(""), url: str = Query("")):
    _check(secret, config.CRON_SECRET)
    base = (url or config.PUBLIC_URL).rstrip("/")
    if not base:
        raise HTTPException(400, "Pass ?url=https://your-app.onrender.com or set PUBLIC_URL")
    res = telegram_client.set_webhook(f"{base}/webhook/telegram")
    telegram_client.set_commands()
    return {"webhook": f"{base}/webhook/telegram", "result": res}


@app.post("/webhook/telegram")
async def telegram_webhook(request: Request, background: BackgroundTasks,
                           x_telegram_bot_api_secret_token: str = Header("")):
    _check(x_telegram_bot_api_secret_token, config.TELEGRAM_WEBHOOK_SECRET)
    update = await request.json()
    cb = update.get("callback_query")
    if cb:
        if config.is_authorized_chat(((cb.get("message") or {}).get("chat") or {}).get("id")):
            background.add_task(_handle_callback, cb)
        return {"ok": True}
    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if not msg or not config.is_authorized_chat(chat_id):
        return {"ok": True}  # silently ignore strangers
    background.add_task(_handle_message, msg)
    return {"ok": True}


def _handle_message(msg: dict) -> None:
    mid = msg["message_id"]
    try:
        database.set_state("last_user_message_at", database.now_iso())
        pipeline.flush_pending()

        # /turnin: as a file caption, or as a reply to a file / solution PDF
        command = (msg.get("caption") or msg.get("text") or "").strip()
        if command.split(" ")[0].split("@")[0].lower() == "/turnin":
            _turnin(msg, command.partition(" ")[2].strip())
            return

        # Files: PDFs / docs / photos -> solve
        doc = msg.get("document")
        photo = (msg.get("photo") or [None])[-1]
        if doc or photo:
            f = doc or photo
            if (f.get("file_size") or 0) > 20 * 1024 * 1024:
                telegram_client.send_text("That file is over Telegram's 20 MB bot download limit.", reply_to=mid)
                return
            telegram_client.send_text("📥 Got it — solving and double-checking with Gemini…",
                                      reply_to=mid)
            path = telegram_client.download_file(f["file_id"])
            pipeline.solve_user_file(path, msg.get("caption", ""), mid, f["file_unique_id"])
            return

        text = (msg.get("text") or "").strip()
        if not text:
            return
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/start" or (cmd == "/help" and not arg.strip()):
            telegram_client.send_text(help_bot.HELP)
            return
        if cmd == "/help":
            telegram_client.send_chat_action("typing")
            telegram_client.send_text(help_bot.answer(arg))
            return
        if cmd == "/poll":
            telegram_client.send_chat_action("typing")
            telegram_client.send_text(_poll_summary(pipeline.poll()))
            return
        if cmd == "/pending":
            telegram_client.send_chat_action("typing")
            telegram_client.send_text(_pending_text())
            return
        known = {"/" + c for c, _ in help_bot.COMMANDS} | {"/start"}
        if cmd.startswith("/") and cmd not in known:
            telegram_client.send_chat_action("typing")
            telegram_client.send_text(help_bot.answer(
                f"I typed the command {text!r}, which the bot doesn't have. What should I use instead?"))
            return
        if cmd == "/done":
            text = f"Mark '{arg}' as Submitted on Notion." if arg else "Mark this assignment as Submitted."
        elif cmd == "/details":
            text = f"Give me the full details of '{arg}'." if arg else "Give me the full details of this assignment."

        replied = None
        if msg.get("reply_to_message"):
            replied = database.item_for_message(msg["reply_to_message"]["message_id"])
        telegram_client.send_chat_action("typing")
        reply = search_agent.answer(text, replied)
        telegram_client.send_text(reply, reply_to=mid if replied else None)
    except Exception as e:  # noqa: BLE001
        log.exception("Message handling failed: %s", e)
        try:
            telegram_client.send_text(f"⚠️ Something went wrong: `{str(e)[:200]}`")
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------ /turnin
def _file_of(msg: dict | None) -> dict | None:
    """{file_id, name} for a document or photo message, else None."""
    if not msg:
        return None
    if msg.get("document"):
        d = msg["document"]
        return {"file_id": d["file_id"], "name": d.get("file_name") or f"file_{msg['message_id']}"}
    if msg.get("photo"):
        return {"file_id": msg["photo"][-1]["file_id"], "name": f"photo_{msg['message_id']}.jpg"}
    return None


def _item_line(item: dict) -> str:
    due = textfmt.nice_date(item.get("due_date"))
    return f"*{item.get('title')}* · {textfmt.short_course(item.get('course_name'))}" + (f" · due {due}" if due else "")


def _turnin(msg: dict, query: str) -> None:
    mid = msg["message_id"]
    replied = msg.get("reply_to_message")
    f = _file_of(msg) or _file_of(replied)
    if not f:
        telegram_client.send_text(
            "Send the file with the caption `/turnin <assignment name>`, "
            "or reply `/turnin` to a file or to one of my solution PDFs.", reply_to=mid)
        return

    item = database.item_for_message(replied["message_id"]) if replied else None
    if not item and query:
        matches = classroom_service.find_assignment(query)
        if len(matches) > 1:
            database.set_state(f"turnin:{mid}", json.dumps(f))
            telegram_client.send_text(
                "Which assignment is this for?", reply_to=mid,
                buttons=[[(f"{m.get('title', '')[:40]} · {(m.get('course_name') or '')[:20]}",
                           f"pick:{mid}:{m['item_id']}")] for m in matches])
            return
        item = matches[0] if matches else None
    _upload_and_reply(f, item, mid)


def _upload_and_reply(f: dict, item: dict | None, reply_to: int, edit_id: int | None = None) -> None:
    telegram_client.send_chat_action("upload_document")
    path = telegram_client.download_file(f["file_id"])
    up = classroom_service.upload_to_drive(path, f["name"])
    head = f"📤 Uploaded *{up['name']}* to Drive → _{config.TURNIN_FOLDER}_"
    if item:
        text = (f"{head}\n{_item_line(item)}\n\nIn Classroom: *Add or create → Google Drive* → pick the file "
                "(top of Recent) → *Turn in*.")
        buttons = [[("Open assignment in Classroom", item.get("alternate_link") or up["webViewLink"])],
                   [("✅ I turned it in", f"done:{item['item_id']}")]]
    else:
        text = (f"{head}\n\nI couldn't tell which assignment this is for. Open it in Classroom, "
                "then *Add or create → Google Drive* → pick the file → *Turn in*.")
        buttons = [[("Open file in Drive", up["webViewLink"])]]
    if edit_id:
        telegram_client.edit_text(edit_id, text, buttons=buttons)
    else:
        telegram_client.send_text(text, reply_to=reply_to, buttons=buttons)


def _mark_submitted(item: dict) -> str:
    page_id = item.get("notion_page_id")
    if not page_id:
        pages = notion_service.search_notion_pages(item.get("title") or "", limit=5)
        page = next((p for p in pages if p.get("classroom_item_id") == item["item_id"]), None) or \
            next((p for p in pages if (p.get("title") or "").strip() == (item.get("title") or "").strip()), None)
        page_id = page and page["notion_page_id"]
    if not page_id:
        return "✅ Noted. (This one has no Notion page, so there was nothing to update.)"
    notion_service.update_notion_status(page_id, "Submitted")
    return "✅ Marked *Submitted* on Notion."


def _handle_callback(cb: dict) -> None:
    data = cb.get("data") or ""
    message = cb.get("message") or {}
    try:
        if data.startswith("pick:"):
            _, user_mid, item_id = data.split(":", 2)
            raw = database.get_state(f"turnin:{user_mid}")
            item = database.get_item(item_id)
            if not raw or not item:
                telegram_client.answer_callback(cb["id"], "That request expired. Send /turnin again.")
                return
            telegram_client.answer_callback(cb["id"], "Uploading…")
            _upload_and_reply(json.loads(raw), item, int(user_mid), edit_id=message.get("message_id"))
        elif data.startswith("done:"):
            item = database.get_item(data[5:])
            if not item:
                telegram_client.answer_callback(cb["id"], "I can't find that assignment any more.")
                return
            result = _mark_submitted(item)
            telegram_client.answer_callback(cb["id"], "Done")
            old = message.get("text") or ""
            keep = [[b] for row in (message.get("reply_markup") or {}).get("inline_keyboard", [])
                    for b in row if b.get("url")]
            telegram_client.edit_text(message["message_id"], f"{old}\n\n{result}",
                                      buttons=[[(b["text"], b["url"]) for b in r] for r in keep] or None)
        else:
            telegram_client.answer_callback(cb["id"])
    except Exception as e:  # noqa: BLE001
        log.exception("Callback failed: %s", e)
        telegram_client.answer_callback(cb["id"], f"⚠️ {str(e)[:150]}")


# ------------------------------------------------------------------ short summaries
def _poll_summary(stats: dict) -> str:
    if stats.get("status") == "already running":
        return "⏳ Already checking Classroom — results will arrive here."
    new, errors = stats.get("new", 0), stats.get("errors", 0)
    if new:
        text = f"✅ {new} new post{'s' if new != 1 else ''} — sent above."
    elif stats.get("seeded"):
        text = f"✅ Indexed {stats['seeded']} existing posts."
    else:
        text = "✅ Checked Classroom — nothing new."
    return text + (f"\n⚠️ {errors} couldn't be processed; I'll retry next check." if errors else "")


def _pending_text() -> str:
    pages = [p for p in notion_service.search_notion_pages("", limit=50) if p.get("status") != "Submitted"]
    if not pages:
        return "🎉 Nothing pending — you're all caught up."
    now = textfmt.now_ist()
    upcoming, overdue = [], []
    for p in pages:
        due = textfmt.parse_due(p.get("due"))
        (overdue if due and due < now else upcoming).append((due, p))

    def block(title: str, rows: list) -> list[str]:
        rows.sort(key=lambda r: (r[0] is None, r[0] or now))
        out, groups = [title], {}
        for due, p in rows:
            groups.setdefault(textfmt.short_course(p.get("course")) or "Other", []).append((due, p))
        for course, items in groups.items():
            out.append(f"\n*{course}*")
            for due, p in items[:8]:
                when = textfmt.nice_date(p.get("due")) or "no due date"
                link = f" · [open]({p['url']})" if p.get("url") else ""
                out.append(f"- {p.get('title')} — {when}{link}")
        return out

    lines = block("📚 *Pending*", upcoming) if upcoming else ["📚 *Pending* — nothing upcoming"]
    if overdue:
        lines += [""] + block("⏰ *Overdue*", overdue)
    return "\n".join(lines)
