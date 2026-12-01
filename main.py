"""Olivander — KIIT Classroom Assistant. FastAPI entrypoint."""
from __future__ import annotations

import hmac
import logging

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

import config
import database
import notion_service
import pipeline
import search_agent
import telegram_client

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")
# httpx logs full request URLs, which include the Telegram bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(title="Olivander — KIIT Classroom Assistant")

HELP = (
    "*Olivander* 🪄 — your KIIT Classroom assistant\n\n"
    "• New Classroom posts are solved (Gemini solves ✍️ then re-checks its own work 🔍) and sent here as PDFs.\n"
    "• Swipe-reply to any PDF: _\"gimme the details\"_, _\"mark this done\"_.\n"
    "• Or just ask: _\"what's due this week?\"_, _\"mark DSA lab 5 submitted\"_.\n"
    "• Send me any PDF or photo of questions and I'll solve it.\n\n"
    "/pending — not yet submitted\n/details <name>\n/done <name>\n/poll — check Classroom now"
)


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
        if cmd in ("/start", "/help"):
            telegram_client.send_text(HELP, reply_to=mid)
            return
        if cmd == "/poll":
            telegram_client.send_text("🔄 Checking Google Classroom…", reply_to=mid)
            stats = pipeline.poll()
            telegram_client.send_text(f"Done: {stats}")
            return
        if cmd == "/pending":
            pages = [p for p in notion_service.search_notion_pages("", limit=50) if p.get("status") != "Submitted"]
            if not pages:
                telegram_client.send_text("🎉 Nothing pending on your Notion board.", reply_to=mid)
                return
            lines = [f"• *{p['title']}* — {p.get('course') or ''} (due {(p.get('due') or '—')[:10]}, {p.get('status')})"
                     for p in pages[:30]]
            telegram_client.send_text("*Pending:*\n" + "\n".join(lines), reply_to=mid)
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
        telegram_client.send_text(reply, reply_to=mid)
    except Exception as e:  # noqa: BLE001
        log.exception("Message handling failed: %s", e)
        try:
            telegram_client.send_text(f"⚠️ Something went wrong: {str(e)[:300]}", reply_to=mid)
        except Exception:  # noqa: BLE001
            pass
