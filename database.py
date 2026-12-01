"""Persistence layer: Postgres (Neon/Supabase) with automatic SQLite fallback for local dev."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import config

USE_PG = bool(config.DATABASE_URL)
if USE_PG:
    import psycopg
    from psycopg.rows import dict_row

SQLITE_PATH = config.BASE_DIR / "local.db"

ITEM_COLUMNS = [
    "item_id", "course_id", "course_name", "item_type", "title", "description",
    "due_date", "raw_text", "solution_text", "drive_links", "alternate_link",
    "notion_page_id", "review_rounds", "review_notes", "pending_delivery",
    "delivered", "created_at",
]

PG_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS classroom_items (
        item_id          TEXT PRIMARY KEY,
        course_id        TEXT,
        course_name      TEXT,
        item_type        TEXT,
        title            TEXT,
        description      TEXT,
        due_date         TEXT,
        raw_text         TEXT,
        solution_text    TEXT,
        drive_links      TEXT,
        alternate_link   TEXT,
        notion_page_id   TEXT,
        review_rounds    INTEGER DEFAULT 0,
        review_notes     TEXT,
        pending_delivery BOOLEAN DEFAULT FALSE,
        delivered        BOOLEAN DEFAULT FALSE,
        created_at       TIMESTAMPTZ DEFAULT now(),
        updated_at       TIMESTAMPTZ DEFAULT now(),
        search_vector    tsvector GENERATED ALWAYS AS (
            to_tsvector('english',
                coalesce(course_name,'') || ' ' || coalesce(title,'') || ' ' ||
                coalesce(description,'') || ' ' || coalesce(raw_text,'') || ' ' ||
                coalesce(solution_text,''))
        ) STORED
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_items_search ON classroom_items USING GIN (search_vector)",
    "CREATE INDEX IF NOT EXISTS idx_items_pending ON classroom_items (pending_delivery) WHERE pending_delivery",
    """
    CREATE TABLE IF NOT EXISTS telegram_messages (
        message_id  BIGINT PRIMARY KEY,
        item_id     TEXT,
        course_name TEXT,
        title       TEXT,
        created_at  TIMESTAMPTZ DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_state (
        key        TEXT PRIMARY KEY,
        value      TEXT,
        updated_at TIMESTAMPTZ DEFAULT now()
    )
    """,
]

SQLITE_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS classroom_items (
        item_id TEXT PRIMARY KEY, course_id TEXT, course_name TEXT, item_type TEXT,
        title TEXT, description TEXT, due_date TEXT, raw_text TEXT, solution_text TEXT,
        drive_links TEXT, alternate_link TEXT, notion_page_id TEXT,
        review_rounds INTEGER DEFAULT 0, review_notes TEXT,
        pending_delivery INTEGER DEFAULT 0, delivered INTEGER DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS telegram_messages (
        message_id INTEGER PRIMARY KEY, item_id TEXT, course_name TEXT, title TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_state (
        key TEXT PRIMARY KEY, value TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """,
]


# One reused Postgres connection. Opening a new one per query costs ~1s when the
# app and the database are in different regions.
_pg_lock = threading.RLock()
_pg_con = None
_pg_last_used = 0.0


def _pg() -> Any:
    global _pg_con
    if _pg_con is not None and not _pg_con.closed and not _pg_con.broken:
        if time.monotonic() - _pg_last_used < 60:
            return _pg_con
        try:  # Neon may have dropped an idle connection
            _pg_con.execute("SELECT 1")
            _pg_con.commit()
            return _pg_con
        except Exception:  # noqa: BLE001
            try:
                _pg_con.close()
            except Exception:  # noqa: BLE001
                pass
    _pg_con = psycopg.connect(config.DATABASE_URL, row_factory=dict_row, connect_timeout=15)
    return _pg_con


@contextmanager
def _conn() -> Iterator[Any]:
    global _pg_con, _pg_last_used
    if USE_PG:
        with _pg_lock:
            con = _pg()
            try:
                yield con
                con.commit()
            except BaseException:
                try:
                    con.rollback()
                except Exception:  # noqa: BLE001
                    _pg_con = None
                raise
            finally:
                _pg_last_used = time.monotonic()
    else:
        con = sqlite3.connect(SQLITE_PATH)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        finally:
            con.close()


def _q(sql: str) -> str:
    return sql if USE_PG else sql.replace("%s", "?")


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def init_db() -> None:
    with _conn() as con:
        for stmt in (PG_SCHEMA if USE_PG else SQLITE_SCHEMA):
            con.execute(stmt)


# ---------------------------------------------------------------- items
def item_exists(item_id: str) -> bool:
    with _conn() as con:
        cur = con.execute(_q("SELECT 1 FROM classroom_items WHERE item_id = %s"), (item_id,))
        return cur.fetchone() is not None


def is_handled(item_id: str) -> bool:
    """True once an item was solved, delivered or queued — failed items get retried next poll."""
    with _conn() as con:
        cur = con.execute(_q(
            "SELECT 1 FROM classroom_items WHERE item_id = %s AND "
            "(delivered = %s OR pending_delivery = %s OR solution_text IS NOT NULL)"),
            (item_id, True if USE_PG else 1, True if USE_PG else 1))
        return cur.fetchone() is not None


def upsert_item(item: dict) -> None:
    data = {k: item.get(k) for k in ITEM_COLUMNS if k in item and k != "created_at"}
    if isinstance(data.get("drive_links"), (list, dict)):
        data["drive_links"] = json.dumps(data["drive_links"])
    cols = list(data)
    placeholders = ", ".join(["%s"] * len(cols))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "item_id")
    sql = (
        f"INSERT INTO classroom_items ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (item_id) DO UPDATE SET {updates}, updated_at = CURRENT_TIMESTAMP"
    )
    with _conn() as con:
        con.execute(_q(sql), tuple(data[c] for c in cols))


def update_item(item_id: str, **fields) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    with _conn() as con:
        con.execute(
            _q(f"UPDATE classroom_items SET {sets}, updated_at = CURRENT_TIMESTAMP WHERE item_id = %s"),
            (*fields.values(), item_id),
        )


def get_item(item_id: str) -> dict | None:
    with _conn() as con:
        cur = con.execute(_q("SELECT * FROM classroom_items WHERE item_id = %s"), (item_id,))
        row = cur.fetchone()
        return _clean(dict(row)) if row else None


def _clean(row: dict) -> dict:
    row.pop("search_vector", None)
    for k, v in list(row.items()):
        if isinstance(v, datetime):
            row[k] = v.isoformat()
    return row


def search_items(query: str, limit: int = 8) -> list[dict]:
    like = f"%{query}%"
    if USE_PG:
        sql = """
            SELECT *, ts_rank(search_vector, websearch_to_tsquery('english', %s)) AS rank
            FROM classroom_items
            WHERE search_vector @@ websearch_to_tsquery('english', %s)
               OR title ILIKE %s OR course_name ILIKE %s
            ORDER BY rank DESC, created_at DESC
            LIMIT %s
        """
        params = (query, query, like, like, limit)
    else:
        sql = """
            SELECT * FROM classroom_items
            WHERE title LIKE ? OR course_name LIKE ? OR description LIKE ?
               OR raw_text LIKE ? OR solution_text LIKE ?
            ORDER BY created_at DESC LIMIT ?
        """
        params = (like, like, like, like, like, limit)
    with _conn() as con:
        return [_clean(r) for r in _rows(con.execute(sql, params))]


def recent_items(limit: int = 10, only_open: bool = False) -> list[dict]:
    with _conn() as con:
        cur = con.execute(
            _q("SELECT * FROM classroom_items WHERE item_type = 'courseWork' ORDER BY created_at DESC LIMIT %s")
            if only_open else
            _q("SELECT * FROM classroom_items ORDER BY created_at DESC LIMIT %s"),
            (limit,),
        )
        return [_clean(r) for r in _rows(cur)]


def coursework_items() -> list[dict]:
    """All indexed assignments (light columns only)."""
    with _conn() as con:
        cur = con.execute(_q(
            "SELECT item_id, course_name, title, due_date, alternate_link, notion_page_id "
            "FROM classroom_items WHERE item_type = 'courseWork'"))
        return [_clean(r) for r in _rows(cur)]


def pending_items() -> list[dict]:
    with _conn() as con:
        cur = con.execute(_q(
            "SELECT * FROM classroom_items WHERE pending_delivery = %s ORDER BY created_at"),
            (True if USE_PG else 1,))
        return [_clean(r) for r in _rows(cur)]


def mark_delivered(item_id: str) -> None:
    update_item(item_id, pending_delivery=False if USE_PG else 0, delivered=True if USE_PG else 1)


def mark_pending(item_id: str) -> None:
    update_item(item_id, pending_delivery=True if USE_PG else 1)


# ---------------------------------------------------------------- telegram mapping
def map_message(message_id: int, item_id: str, course_name: str = "", title: str = "") -> None:
    with _conn() as con:
        con.execute(_q(
            "INSERT INTO telegram_messages (message_id, item_id, course_name, title) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (message_id) DO NOTHING"), (message_id, item_id, course_name, title))


def item_for_message(message_id: int) -> dict | None:
    with _conn() as con:
        cur = con.execute(_q("SELECT item_id FROM telegram_messages WHERE message_id = %s"), (message_id,))
        row = cur.fetchone()
    return get_item(dict(row)["item_id"]) if row else None


# ---------------------------------------------------------------- state
def get_state(key: str, default: str | None = None) -> str | None:
    with _conn() as con:
        row = con.execute(_q("SELECT value FROM bot_state WHERE key = %s"), (key,)).fetchone()
        return dict(row)["value"] if row else default


def set_state(key: str, value: str) -> None:
    with _conn() as con:
        con.execute(_q(
            "INSERT INTO bot_state (key, value, updated_at) VALUES (%s, %s, CURRENT_TIMESTAMP) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP"),
            (key, value))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
