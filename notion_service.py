"""Notion integration (API 2025-09-03 data-source model)."""
from __future__ import annotations

import logging
import re

from notion_client import APIResponseError, Client

import config
import database

log = logging.getLogger("notion")

STATUS_OPTIONS = ["Ready to Write", "In Progress", "Submitted"]
DB_TITLE = "Olivander Assignments"
RT_LIMIT = 1900
CODE_LANGS = {
    "py": "python", "python": "python", "c": "c", "cpp": "c++", "c++": "c++", "java": "java",
    "js": "javascript", "javascript": "javascript", "ts": "typescript", "sql": "sql", "bash": "bash",
    "sh": "shell", "shell": "shell", "html": "html", "css": "css", "json": "json", "r": "r",
    "matlab": "matlab", "go": "go", "rust": "rust", "kotlin": "kotlin", "csharp": "c#", "c#": "c#",
}

_client: Client | None = None
_ds_id: str | None = None


def client() -> Client:
    global _client
    if _client is None:
        _client = Client(auth=config.NOTION_TOKEN)
    return _client


def _title_rt(text: str) -> list[dict]:
    return [{"type": "text", "text": {"content": text[:RT_LIMIT]}}]


def _initial_properties() -> dict:
    return {
        "Name": {"title": {}},
        "Course": {"select": {}},
        "Due Date": {"date": {}},
        "Status": {"select": {"options": [{"name": s} for s in STATUS_OPTIONS]}},
        "Drive Link": {"url": {}},
        "Classroom Item ID": {"rich_text": {}},
        "Review": {"rich_text": {}},
    }


def data_source_id() -> str:
    """Resolve NOTION_DATABASE_ID (database or parent page) to a data source id, creating a DB if needed."""
    global _ds_id
    if _ds_id:
        return _ds_id
    cached = database.get_state("notion_data_source_id")
    if cached:
        _ds_id = cached
        return cached
    nid = config.NOTION_DATABASE_ID
    c = client()
    try:
        db = c.databases.retrieve(database_id=nid)
        _ds_id = db["data_sources"][0]["id"]
    except APIResponseError as e:
        if "is a page" not in str(e):
            raise
        # The ID is a page: reuse an existing child database or create one inside it.
        for blk in c.blocks.children.list(block_id=nid, page_size=100)["results"]:
            if blk["type"] == "child_database" and blk["child_database"].get("title") == DB_TITLE:
                _ds_id = c.databases.retrieve(database_id=blk["id"])["data_sources"][0]["id"]
                break
        if not _ds_id:
            log.info("Creating Notion database '%s' inside page %s", DB_TITLE, nid)
            db = c.databases.create(parent={"type": "page_id", "page_id": nid}, title=_title_rt(DB_TITLE),
                                    is_inline=True, initial_data_source={"properties": _initial_properties()})
            _ds_id = db["data_sources"][0]["id"]
    database.set_state("notion_data_source_id", _ds_id)
    return _ds_id


def _status_type() -> str:
    props = client().data_sources.retrieve(data_source_id=data_source_id())["properties"]
    return props.get("Status", {}).get("type", "select")


def ensure_schema() -> dict:
    ds = data_source_id()
    props = client().data_sources.retrieve(data_source_id=ds)["properties"]
    updates: dict = {}
    title_name = next((n for n, p in props.items() if p["type"] == "title"), None)
    if title_name and title_name != "Name":
        updates[title_name] = {"name": "Name"}
    for name, spec in _initial_properties().items():
        if name == "Name":
            continue
        if name not in props:
            updates[name] = spec
        elif name == "Status" and props[name]["type"] == "select":
            have = {o["name"] for o in props[name]["select"].get("options", [])}
            if not set(STATUS_OPTIONS) <= have:
                opts = props[name]["select"]["options"] + [{"name": s} for s in STATUS_OPTIONS if s not in have]
                updates[name] = {"select": {"options": [{"name": o["name"]} for o in opts]}}
    if updates:
        client().data_sources.update(data_source_id=ds, properties=updates)
        log.info("Notion schema updated: %s", list(updates))
    return {"data_source_id": ds, "updated": list(updates)}


# ------------------------------------------------------------------ markdown -> blocks
def _rich(text: str) -> list[dict]:
    """Convert inline **bold**, *italic*, `code` into Notion rich_text, chunked under the 2000-char limit."""
    out: list[dict] = []
    for tok in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
        if not tok:
            continue
        ann = {}
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            tok, ann = tok[2:-2], {"bold": True}
        elif tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            tok, ann = tok[1:-1], {"code": True}
        for i in range(0, len(tok), RT_LIMIT):
            piece = {"type": "text", "text": {"content": tok[i:i + RT_LIMIT]}}
            if ann:
                piece["annotations"] = ann
            out.append(piece)
    return out[:100] or [{"type": "text", "text": {"content": ""}}]


def _block(kind: str, text: str) -> dict:
    return {"object": "block", "type": kind, kind: {"rich_text": _rich(text)}}


def markdown_to_blocks(md: str) -> list[dict]:
    blocks: list[dict] = []
    lines = md.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("```"):
            lang = CODE_LANGS.get(s[3:].strip().lower(), "plain text")
            code, i = [], i + 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i]); i += 1
            body = "\n".join(code)
            chunks = [body[j:j + RT_LIMIT] for j in range(0, len(body), RT_LIMIT)] or [""]
            blocks.append({"object": "block", "type": "code", "code": {
                "language": lang, "rich_text": [{"type": "text", "text": {"content": c}} for c in chunks[:100]]}})
        elif m := re.match(r"^(#{1,6})\s+(.*)", s):
            blocks.append(_block(f"heading_{min(len(m.group(1)), 3)}", m.group(2)))
        elif re.match(r"^[-*+]\s+", s):
            blocks.append(_block("bulleted_list_item", re.sub(r"^[-*+]\s+", "", s)))
        elif re.match(r"^\d+[.)]\s+", s):
            blocks.append(_block("numbered_list_item", re.sub(r"^\d+[.)]\s+", "", s)))
        elif re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        elif s:
            blocks.append(_block("paragraph", s))
        i += 1
    return blocks


# ------------------------------------------------------------------ pages
def _props(item: dict, review_line: str) -> dict:
    status_type = _status_type()
    props = {
        "Name": {"title": _title_rt(item.get("title") or "Untitled")},
        "Course": {"select": {"name": (item.get("course_name") or "Other")[:100].replace(",", " ")}},
        "Status": {status_type: {"name": "Ready to Write"}},
        "Classroom Item ID": {"rich_text": _title_rt(item.get("item_id", ""))},
        "Review": {"rich_text": _title_rt(review_line)},
    }
    if item.get("due_date"):
        props["Due Date"] = {"date": {"start": item["due_date"]}}
    link = item.get("alternate_link") or next((m.get("url") for m in item.get("materials", []) if m.get("url")), None)
    if link:
        props["Drive Link"] = {"url": link}
    return props


def create_page(item: dict, solution_md: str, review_line: str = "") -> tuple[str, str]:
    """Create a page with metadata + solution. Returns (page_id, url)."""
    header: list[dict] = []
    if item.get("description"):
        header += [_block("heading_2", "Assignment"), *markdown_to_blocks(item["description"])]
    links = [m for m in item.get("materials", []) if m.get("url")]
    if links:
        header.append(_block("heading_3", "Attachments"))
        header += [{"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": [
            {"type": "text", "text": {"content": m.get("title") or m["url"], "link": {"url": m["url"]}}}]}}
            for m in links]
    blocks = header + [_block("heading_2", "Solution"), *markdown_to_blocks(solution_md)]
    c = client()
    page = c.pages.create(parent={"type": "data_source_id", "data_source_id": data_source_id()},
                          properties=_props(item, review_line), children=blocks[:100])
    for j in range(100, len(blocks), 100):
        c.blocks.children.append(block_id=page["id"], children=blocks[j:j + 100])
    return page["id"], page.get("url", "")


def _summarize(page: dict) -> dict:
    p = page.get("properties", {})

    def text(prop):
        v = p.get(prop, {})
        arr = v.get("title") or v.get("rich_text") or []
        return "".join(t.get("plain_text", "") for t in arr)

    status = p.get("Status", {})
    status_val = (status.get("select") or status.get("status") or {}) or {}
    return {
        "notion_page_id": page["id"], "title": text("Name"), "url": page.get("url"),
        "course": (p.get("Course", {}).get("select") or {}).get("name"),
        "status": status_val.get("name"),
        "due": (p.get("Due Date", {}).get("date") or {}).get("start"),
        "classroom_item_id": text("Classroom Item ID"),
    }


def search_notion_pages(query: str = "", limit: int = 10) -> list[dict]:
    kwargs: dict = {"data_source_id": data_source_id(), "page_size": limit,
                    "sorts": [{"timestamp": "created_time", "direction": "descending"}]}
    if query:
        ors: list[dict] = [{"property": "Name", "title": {"contains": query}}]
        course_prop = client().data_sources.retrieve(data_source_id=data_source_id())["properties"].get("Course", {})
        course = next((o["name"] for o in course_prop.get("select", {}).get("options", [])
                       if o["name"].lower() == query.strip().lower()), None)
        if course:  # filtering on a non-existent select option is a 400 in Notion
            ors.append({"property": "Course", "select": {"equals": course}})
        kwargs["filter"] = {"or": ors}
    res = client().data_sources.query(**kwargs)["results"]
    if not res and query:  # fall back to word-level matching
        words = [w for w in re.findall(r"\w+", query) if len(w) > 2]
        if words:
            kwargs["filter"] = {"or": [{"property": "Name", "title": {"contains": w}} for w in words[:10]]}
            res = client().data_sources.query(**kwargs)["results"]
    return [_summarize(p) for p in res]


def update_notion_status(notion_page_id: str, status: str) -> dict:
    match = next((s for s in STATUS_OPTIONS if s.lower() == status.strip().lower()), None)
    if not match:
        low = status.lower()
        match = "Submitted" if any(w in low for w in ("done", "submit", "complete", "finish")) else \
                "In Progress" if "progress" in low or "start" in low else "Ready to Write"
    page = client().pages.update(page_id=notion_page_id,
                                 properties={"Status": {_status_type(): {"name": match}}})
    return _summarize(page)


def page_url(notion_page_id: str) -> str:
    return client().pages.retrieve(page_id=notion_page_id).get("url", "")
