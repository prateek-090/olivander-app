"""Two-way Telegram assistant: Gemini with automatic function calling over Postgres, Notion and Classroom."""
from __future__ import annotations

import json
import logging

from google.genai import types

import classroom_service
import database
import help_bot
import config
import llm
import notion_service
import textfmt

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
- Deadlines, "what's due", "latest/last/next assignment", "anything for <course>": call list_assignments
  (it is sorted by due date and already has short course names and formatted dates — use them as given).
- "Due", "pending", "upcoming" mean a due date ON OR AFTER today (given below). Never list past-due items as due.
  If nothing is due, reply in one line, e.g. "📭 Nothing due right now." and on the next line the most recent
  past deadline for context: "Last deadline: <title> (<short course>) · <date>".

STYLE (Telegram chat, keep it clean and minimal)
- No greeting, no preamble ("Here are…"), no closing tips or offers. Start with the answer.
- Lists: a header line with an emoji (e.g. "📚 *Due soon*"), then items grouped under a *bold short course name*.
  Shorten course names: drop batch/semester/year codes, e.g. "B22_LAFA_Autumn_2026" → "LAFA",
  "B22 CSE 1st Semester 1st Yr. B. Tech. 2026 AB" → "CSE". One blank line between groups.
- One line per item: "- Title — Fri 5 Dec · [open](classroom_link)". Dates as "Fri 5 Dec"; add the year only if it
  isn't the current year. Never paste raw URLs; always use [open](url) or [Notion](url).
- At most 8 items; if there are more, end with "+N more — /pending".
- Markdown only: *bold*, _italic_, `code`, [label](url), "- " bullets. No tables, no headings with #.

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


def list_assignments(course: str = "", when: str = "upcoming", limit: int = 10) -> str:
    """List assignments sorted by due date, with short course names and display-ready dates.

    Args:
        course: Optional course filter, e.g. "LAFA", "chemistry", "CSE". Empty for all courses.
        when: "upcoming" (has a due date today or later, soonest first), "past" (already due, most recent
            first) or "all" (also includes assignments with no due date).
        limit: Maximum number of assignments to return.
    """
    now = textfmt.now_ist()
    rows = []
    for r in database.coursework_items():
        short = textfmt.short_course(r.get("course_name"))
        if course and course.lower() not in f"{r.get('course_name')} {short}".lower():
            continue
        due = textfmt.parse_due(r.get("due_date"))
        past = bool(due and due < now)
        if when == "upcoming" and (past or not due):  # undated items aren't "due"
            continue
        if when == "past" and not past:
            continue
        rows.append((due, {"item_id": r["item_id"], "title": r.get("title"), "course": short,
                           "due": textfmt.nice_date(r.get("due_date")) or "no due date",
                           "status": "past due" if past else "upcoming",
                           "link": r.get("alternate_link"), "notion_page_id": r.get("notion_page_id")}))
    far = now.replace(year=now.year + 50)
    rows.sort(key=lambda t: t[0] or far, reverse=(when == "past"))
    return json.dumps({"today": textfmt.nice_date(now.isoformat()), "count": len(rows),
                       "assignments": [r for _, r in rows[:max(1, min(limit, 25))]]}, default=str)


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


TOOLS = [list_assignments, search_indexed_items, get_item_details, search_notion_pages, update_notion_status, search_live_classroom]


def _today_line() -> str:
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    return f"\n\nToday is {now:%A %d %B %Y}, {now:%H:%M} India time."


def answer(user_text: str, replied_item: dict | None = None) -> str:
    prompt = user_text
    if replied_item:
        prompt = (f"[The student swipe-replied to the message for item_id={replied_item['item_id']} — "
                  f"{replied_item.get('course_name')}: {replied_item.get('title')} "
                  f"(notion_page_id={replied_item.get('notion_page_id')}). Treat 'this/it' as that item.]\n\n"
                  f"{user_text}")
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM + _today_line(), tools=TOOLS, temperature=0.2,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=8))
    text, _, _ = llm.gemini_generate(prompt, cfg, config.GEMINI_CHAT_MODELS)
    return text or "I couldn't find anything for that."
