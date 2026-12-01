"""Two-way Telegram assistant: Gemini with automatic function calling over Postgres, Notion and Classroom."""
from __future__ import annotations

import json
import logging

from google.genai import types

import classroom_service
import database
import help_bot
import llm
import notion_service

log = logging.getLogger("agent")

SYSTEM = """You are Olivander, a KIIT student's personal assignment assistant on Telegram.
You can search the indexed assignments database, the student's Notion assignment board and live
Google Classroom, fetch full details, and update Notion statuses (Ready to Write / In Progress / Submitted).

Guidelines:
- Always use tools to look things up; never invent assignments, dates or links.
- Search the indexed DB first, then Notion, then live Classroom if nothing is found.
- "details" requests: give course, title, due date, the full assignment text (trimmed if huge),
  attachment/Drive links and the Notion page URL.
- "mark X done/submitted/in progress": find the right Notion page, then call update_notion_status.
  If several pages match ambiguously, list them and ask which one.
- Questions about how to use the bot ("how do I turn in?", "what does /done do?"): answer from the
  BOT MANUAL below with short steps and the exact command, without calling tools.
- Reply concisely in Telegram Markdown (*bold*, `code`, plain links). Keep replies under ~3500 chars.

BOT MANUAL
""" + help_bot.MANUAL


def search_indexed_items(query: str) -> str:
    """Full-text search of already-processed Classroom items (assignments, announcements, materials).

    Args:
        query: Keywords such as a subject, title words or topic.
    """
    rows = database.search_items(query, limit=6)
    return json.dumps([{k: r.get(k) for k in ("item_id", "course_name", "item_type", "title", "due_date",
                                              "notion_page_id", "alternate_link")}
                       | {"description": (r.get("description") or "")[:600]} for r in rows], default=str)


def get_item_details(item_id: str) -> str:
    """Get the full stored record of one item: description, extracted attachment text, solution and links.

    Args:
        item_id: The item_id returned by search_indexed_items (e.g. "courseWork:123").
    """
    r = database.get_item(item_id)
    if not r:
        return json.dumps({"error": "not found"})
    out = {k: r.get(k) for k in ("item_id", "course_name", "item_type", "title", "due_date", "description",
                                 "drive_links", "alternate_link", "review_rounds", "review_notes")}
    out["attachment_text"] = (r.get("raw_text") or "")[:6000]
    out["solution_preview"] = (r.get("solution_text") or "")[:3000]
    if r.get("notion_page_id"):
        try:
            out["notion_url"] = notion_service.page_url(r["notion_page_id"])
        except Exception as e:  # noqa: BLE001
            out["notion_url_error"] = str(e)[:100]
        out["notion_page_id"] = r["notion_page_id"]
    return json.dumps(out, default=str)


def search_notion_pages(query: str) -> str:
    """Search the Notion assignments board by title words or course name. Empty query lists recent pages.

    Args:
        query: Title keywords or course name ("" for most recent).
    """
    return json.dumps(notion_service.search_notion_pages(query, limit=8), default=str)


def update_notion_status(notion_page_id: str, status: str) -> str:
    """Change a Notion assignment page's Status.

    Args:
        notion_page_id: The Notion page id.
        status: One of "Ready to Write", "In Progress", "Submitted".
    """
    return json.dumps(notion_service.update_notion_status(notion_page_id, status), default=str)


def search_live_classroom(query: str) -> str:
    """Search live Google Classroom (all active courses) for posts matching keywords. Slower; use as last resort.

    Args:
        query: Keywords to match in course name, title or description.
    """
    try:
        return json.dumps(classroom_service.search_live(query, limit=6), default=str)
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": str(e)[:200]})


TOOLS = [search_indexed_items, get_item_details, search_notion_pages, update_notion_status, search_live_classroom]


def answer(user_text: str, replied_item: dict | None = None) -> str:
    prompt = user_text
    if replied_item:
        prompt = (f"[The student swipe-replied to the message for item_id={replied_item['item_id']} — "
                  f"{replied_item.get('course_name')}: {replied_item.get('title')} "
                  f"(notion_page_id={replied_item.get('notion_page_id')}). Treat 'this/it' as that item.]\n\n"
                  f"{user_text}")
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM, tools=TOOLS, temperature=0.2,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=8))
    text, _, _ = llm.gemini_generate(prompt, cfg)
    return text or "I couldn't find anything for that."
