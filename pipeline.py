"""Classroom -> Solver -> PDF -> Notion -> Telegram pipeline."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import classroom_service
import config
import database
import notion_service
import pdf_builder
import solver
import telegram_client

log = logging.getLogger("pipeline")
_poll_lock = threading.Lock()

TYPE_LABEL = {"courseWork": "📝 New assignment", "announcement": "📣 New announcement",
              "courseWorkMaterial": "📚 New material", "telegram": "📎 Your file"}


def _caption(item: dict, status_line: str, notion_url: str = "") -> str:
    lines = [f"{TYPE_LABEL.get(item['item_type'], '📄')} — {item.get('course_name')}",
             f"{item.get('title')}"]
    if item.get("due_date"):
        lines.append(f"Due: {item['due_date'][:16].replace('T', ' ')} UTC")
    if status_line:
        lines.append(status_line)
    if notion_url:
        lines.append(f"Notion: {notion_url}")
    lines.append("↩️ Swipe-reply to ask about or update this one.")
    return "\n".join(lines)


def _store_base(item: dict, raw_text: str) -> None:
    database.upsert_item({
        "item_id": item["item_id"], "course_id": item.get("course_id"), "course_name": item.get("course_name"),
        "item_type": item.get("item_type"), "title": item.get("title"), "description": item.get("description"),
        "due_date": item.get("due_date"), "raw_text": raw_text,
        "drive_links": json.dumps(item.get("materials", [])), "alternate_link": item.get("alternate_link"),
    })


def process_item(item: dict, files: list[dict] | None = None, raw_text: str | None = None,
                 reply_to: int | None = None) -> None:
    log.info("Processing %s — %s", item["item_id"], item.get("title"))
    if raw_text is None:
        raw_text, files = classroom_service.gather_attachments(item)
    files = files or []
    _store_base(item, raw_text)

    # Plain announcements with nothing to solve: just forward the text.
    if item["item_type"] == "announcement" and not files and len(raw_text) < 50:
        msg = f"📣 *{item.get('course_name')}*\n{item.get('description') or item.get('title')}"
        if item.get("alternate_link"):
            msg += f"\n{item['alternate_link']}"
        try:
            ids = telegram_client.send_text(msg)
            database.map_message(ids[0], item["item_id"], item.get("course_name", ""), item.get("title", ""))
            database.mark_delivered(item["item_id"])
        except Exception as e:  # noqa: BLE001
            log.error("Announcement send failed: %s", e)
        return

    telegram_client.send_chat_action("upload_document")
    sol = solver.solve(item, raw_text, files)
    md = sol.full_markdown()
    database.update_item(item["item_id"], solution_text=md, review_rounds=sol.rounds,
                         review_notes=solver.solution_meta_json(sol))

    notion_url = ""
    try:
        page_id, notion_url = notion_service.create_page(item, md, sol.status_line)
        database.update_item(item["item_id"], notion_page_id=page_id)
    except Exception as e:  # noqa: BLE001
        log.error("Notion page failed for %s: %s", item["item_id"], e)

    deliver(item["item_id"], status_line=sol.status_line, notion_url=notion_url, reply_to=reply_to)


def deliver(item_id: str, status_line: str = "", notion_url: str = "", reply_to: int | None = None) -> bool:
    item = database.get_item(item_id)
    if not item:
        return False
    try:
        if not status_line and item.get("review_notes"):
            meta = json.loads(item["review_notes"])
            status_line = (f"✅ Verified in {meta['rounds']} round(s)" if meta.get("verified")
                           else f"⚠ {len(meta.get('unresolved', []))} unresolved note(s)")
        if not notion_url and item.get("notion_page_id"):
            try:
                notion_url = notion_service.page_url(item["notion_page_id"])
            except Exception:  # noqa: BLE001
                pass
        pdf = pdf_builder.build_pdf(item.get("course_name") or "Course", item.get("title") or "Untitled",
                                    item.get("due_date"), item.get("solution_text") or "", status_line)
        telegram_client.send_pdf(pdf, _caption(item, status_line, notion_url), item=item, reply_to=reply_to)
        database.mark_delivered(item_id)
        return True
    except Exception as e:  # noqa: BLE001
        log.error("Delivery failed for %s, queued: %s", item_id, e)
        database.mark_pending(item_id)
        return False


def flush_pending() -> int:
    sent = 0
    for it in database.pending_items():
        if it.get("solution_text"):
            sent += deliver(it["item_id"])
    return sent


def poll() -> dict:
    """One full polling pass. Safe to call concurrently (second caller returns immediately)."""
    if not _poll_lock.acquire(blocking=False):
        return {"status": "already running"}
    stats = {"new": 0, "seeded": 0, "errors": 0}
    try:
        first_run = database.get_state("initialized") is None
        for item in classroom_service.fetch_all_items():
            if database.is_handled(item["item_id"]):
                continue
            fails = int(database.get_state(f"fail:{item['item_id']}", "0") or 0)
            if fails >= 5:
                continue
            if first_run and not classroom_service.is_recent(item, config.BACKFILL_DAYS):
                # First run: index old items silently so you are not flooded.
                _store_base(item, "")
                database.mark_delivered(item["item_id"])
                stats["seeded"] += 1
                continue
            try:
                process_item(item)
                stats["new"] += 1
            except Exception as e:  # noqa: BLE001
                stats["errors"] += 1
                database.set_state(f"fail:{item['item_id']}", str(fails + 1))
                if fails + 1 == 5:
                    telegram_client.send_text(f"⚠️ Gave up on *{item.get('title')}* after 5 failed attempts: {str(e)[:200]}")
                log.exception("Item %s failed: %s", item["item_id"], e)
        if first_run:
            database.set_state("initialized", database.now_iso())
            if stats["seeded"]:
                telegram_client.send_text(
                    f"👋 Olivander is connected. Indexed {stats['seeded']} existing Classroom posts "
                    "(not solved). New ones will be solved and sent here automatically.")
        stats["flushed"] = flush_pending()
        database.set_state("last_poll", database.now_iso())
        log.info("Poll done: %s", stats)
        return stats
    finally:
        _poll_lock.release()


def solve_user_file(path: Path, caption: str, message_id: int, file_key: str) -> None:
    """Solve a PDF/photo/doc the user sent directly to the bot."""
    text, files = classroom_service.extract_file(path)
    item = {"item_id": f"telegram:{file_key}", "course_id": "", "course_name": "Telegram upload",
            "item_type": "telegram", "title": (caption or path.stem)[:90], "description": caption,
            "due_date": None, "materials": []}
    process_item(item, files=files, raw_text=text, reply_to=message_id)
