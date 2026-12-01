"""Small helpers that keep Telegram messages short and readable."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

_NOISE = re.compile(
    r"\b(?:B\d{2}|\d{4}|\d+(?:st|nd|rd|th)|Semester|Sem|Yr\.?|Year|B\.?\s?Tech\.?|Autumn|Spring|Summer|Winter)\b\.?",
    re.I)


def short_course(name: str | None) -> str:
    """'B22_LAFA_Autumn_2026' → 'LAFA', 'B22 CSE 1st Semester 1st Yr. B. Tech. 2026 AB' → 'CSE'."""
    if not name:
        return ""
    s = re.sub(r"\([^)]*\)", " ", name.replace("_", " "))  # '(Thursday)'
    s = _NOISE.sub(" ", s)
    s = re.sub(r"(?:\s*[-–]\s*){2,}", " ", f" {s} ")  # separators left between removed codes
    s = re.sub(r"\s+[A-Z]{1,2}\d?$", "", s.strip())  # trailing section code like 'AB'
    s = re.sub(r"\s{2,}", " ", s).strip(" -·.,")
    return s or name[:25]


def now_ist() -> datetime:
    return datetime.now(IST)


def parse_due(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=IST)).astimezone(IST)


def nice_date(value: str | None) -> str:
    """ISO date → 'Fri 5 Dec' (with the year only when it isn't this year)."""
    d = parse_due(value)
    if not d:
        return ""
    out = f"{d:%a} {d.day} {d:%b}"
    return out if d.year == now_ist().year else f"{out} {d.year}"
