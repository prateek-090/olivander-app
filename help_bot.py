"""Bot commands, the /help menu, and Gemini-powered answers to "how do I…" questions."""
from __future__ import annotations

import logging

from google.genai import types

import config
import llm

log = logging.getLogger("help")

# Single source of truth for the Telegram command menu (shown when you type "/").
COMMANDS = [
    ("help", "How to use the bot, or ask: /help <question>"),
    ("pending", "Assignments you haven't submitted yet"),
    ("details", "Full details of an assignment: /details <name>"),
    ("turnin", "Upload your file for an assignment: /turnin <name>"),
    ("done", "Mark an assignment submitted: /done <name>"),
    ("poll", "Check Google Classroom for new posts now"),
]

HELP = (
    "🪄 *Olivander*\n"
    "I check Classroom at 6 AM & 6:30 PM, solve new work and send it here.\n\n"
    "/pending — what's left to submit\n"
    "/details `name` — everything about one\n"
    "/turnin `name` — as a file caption → Drive + Classroom link\n"
    "/done `name` — mark submitted\n"
    "/poll — check now\n\n"
    "Or just send a PDF / photo, or ask me anything.\n"
    "/help `question` — how do I…?"
)

MANUAL = """Olivander is a personal Telegram bot for one KIIT student. Facts about how it works:

AUTOMATIC
- Twice a day, at 6:00 AM and 6:30 PM India time (outside class hours), it checks Google Classroom (all active
  courses) for new assignments, announcements and materials. /poll checks immediately at any time.
- New assignments are solved by Gemini, then a second strict-examiner Gemini pass reviews and the answer is revised
  until approved. The solution is saved to a Notion page and sent to Telegram as a PDF.
- Old posts from before the bot was set up are only indexed, never solved or sent.

COMMANDS
- /help — show the command list. /help <question> — ask how to do something.
- /pending — lists Notion assignments whose status is not "Submitted".
- /details <name> — full assignment text, course, due date, attachment links and Notion link.
- /turnin <name> — must be the CAPTION of a file (PDF, doc or photo), or a reply to a file / to one of the bot's
  solution PDFs. The bot uploads the file to the student's Google Drive folder "Olivander turn-ins" and replies with
  two buttons: "Open assignment in Classroom" and "✅ I turned it in". In Classroom the student taps
  "Add or create → Google Drive", picks the file (top of Recent), then "Turn in". Tapping "✅ I turned it in"
  marks it Submitted on Notion. If the name matches several assignments, the bot shows buttons to pick one.
  Replying /turnin to the bot's own solution PDF needs no name.
- /done <name> — marks the assignment Submitted on Notion (does not submit on Classroom).
- /poll — checks Classroom immediately instead of waiting for the next scheduled check (6:00 AM / 6:30 PM).

OTHER
- Sending a PDF or photo WITHOUT a /turnin caption makes the bot solve the questions in it.
- Swipe-replying to a bot message and typing a request (e.g. "details", "mark this done") acts on that assignment.
- Plain questions ("what's due this week?") are answered by searching the indexed assignments, Notion and Classroom.
- Statuses on Notion: Ready to Write, In Progress, Submitted.

LIMITS (be honest about these)
- The bot can NOT press "Turn in" on Classroom itself: Google only allows that for assignments created by the same
  app, so the student always taps Turn in themselves (via the /turnin link).
- Telegram bots can only download files up to 20 MB.
- Free hosting: the server sleeps between checks, so the first reply after a quiet period can take ~1 minute
  while it wakes up. Later replies are fast.
- The bot can't see grades or private comments, and can't message teachers.
"""

SYSTEM = (
    "You are the help desk for the Olivander Telegram bot. Answer the student's question using ONLY the manual "
    "below. Keep it clean and minimal: no greeting, no preamble, no closing tips. Start with the answer. "
    "Use 2-5 short numbered steps when there are steps, and show the exact command in `backticks`. "
    "If the manual doesn't cover it, say so in one line and suggest the closest command. "
    "Markdown only: *bold*, `code`, numbered lines. Under 600 characters.\n\n" + MANUAL
)


def answer(question: str) -> str:
    """Gemini answer from the manual; falls back to the static menu if Gemini is unavailable."""
    try:
        cfg = types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0.2, max_output_tokens=600)
        text, _, _ = llm.gemini_generate(question, cfg, config.GEMINI_CHAT_MODELS)
        return text.strip() or HELP
    except Exception as e:  # noqa: BLE001
        log.warning("Help answer failed, sending menu: %s", e)
        return "I couldn't reach Gemini just now, so here's the menu:\n\n" + HELP
