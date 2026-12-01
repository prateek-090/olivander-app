"""Google Classroom polling + Drive attachment download + text extraction."""
from __future__ import annotations

import io
import json
import logging
import mimetypes
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymupdf
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

import config

log = logging.getLogger("classroom")

MAX_INLINE_PDF_BYTES = 20 * 1024 * 1024
MAX_RENDER_PAGES = 30
GOOGLE_EXPORTS = {
    "application/vnd.google-apps.document": "application/pdf",
    "application/vnd.google-apps.spreadsheet": "application/pdf",
    "application/vnd.google-apps.presentation": "application/pdf",
    "application/vnd.google-apps.drawing": "application/pdf",
}
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_creds: Credentials | None = None


# ------------------------------------------------------------------ auth
def get_credentials() -> Credentials:
    global _creds
    if _creds is None:
        raw = config.GOOGLE_TOKEN_JSON
        if not raw and (config.BASE_DIR / "token.json").exists():
            raw = (config.BASE_DIR / "token.json").read_text()
        if not raw:
            raise RuntimeError("GOOGLE_TOKEN_JSON is not set. Run auth_once.py first.")
        _creds = Credentials.from_authorized_user_info(json.loads(raw), config.GOOGLE_SCOPES)
    if not _creds.valid:
        _creds.refresh(Request())
    return _creds


def classroom():
    return build("classroom", "v1", credentials=get_credentials(), cache_discovery=False)


def drive():
    return build("drive", "v3", credentials=get_credentials(), cache_discovery=False)


# ------------------------------------------------------------------ listing
def _paginate(method, key: str, max_pages: int = 5, **kwargs) -> list[dict]:
    out, token = [], None
    for _ in range(max_pages):
        resp = method(pageToken=token, **kwargs).execute()
        out.extend(resp.get(key, []))
        token = resp.get("nextPageToken")
        if not token:
            break
    return out


def list_courses() -> list[dict]:
    return _paginate(classroom().courses().list, "courses", courseStates=["ACTIVE"], pageSize=100)


def _due(cw: dict) -> str | None:
    d = cw.get("dueDate")
    if not d:
        return None
    t = cw.get("dueTime") or {}
    dt = datetime(d["year"], d["month"], d["day"], t.get("hours", 23), t.get("minutes", 59), tzinfo=timezone.utc)
    return dt.isoformat()


def _materials(raw: dict) -> list[dict]:
    out = []
    for m in raw.get("materials", []) or []:
        if "driveFile" in m:
            f = m["driveFile"].get("driveFile", {})
            out.append({"kind": "drive", "id": f.get("id"), "title": f.get("title"), "url": f.get("alternateLink")})
        elif "link" in m:
            out.append({"kind": "link", "title": m["link"].get("title"), "url": m["link"].get("url")})
        elif "youtubeVideo" in m:
            v = m["youtubeVideo"]
            out.append({"kind": "youtube", "title": v.get("title"), "url": v.get("alternateLink")})
        elif "form" in m:
            out.append({"kind": "form", "title": m["form"].get("title"), "url": m["form"].get("formUrl")})
    return out


def _normalize(kind: str, raw: dict, course: dict) -> dict:
    text = raw.get("text") or raw.get("description") or ""
    title = raw.get("title") or (text.strip().splitlines()[0][:90] if text.strip() else f"{kind} post")
    return {
        "item_id": f"{kind}:{raw['id']}",
        "course_id": course["id"],
        "course_name": course.get("name", "Course"),
        "item_type": kind,
        "title": title,
        "description": text,
        "due_date": _due(raw) if kind == "courseWork" else None,
        "alternate_link": raw.get("alternateLink"),
        "creation_time": raw.get("creationTime"),
        "materials": _materials(raw),
    }


def fetch_course_items(course: dict, page_size: int = 20) -> list[dict]:
    svc = classroom().courses()
    sources = [
        ("courseWork", svc.courseWork().list, "courseWork"),
        ("announcement", svc.announcements().list, "announcements"),
        ("courseWorkMaterial", svc.courseWorkMaterials().list, "courseWorkMaterial"),
    ]
    items = []
    for kind, method, key in sources:
        try:
            resp = method(courseId=course["id"], pageSize=page_size, orderBy="updateTime desc").execute()
            items += [_normalize(kind, r, course) for r in resp.get(key, [])]
        except HttpError as e:
            log.warning("Skipping %s for %s: %s", kind, course.get("name"), e.status_code)
    return items


def fetch_all_items() -> list[dict]:
    items = []
    for course in list_courses():
        items += fetch_course_items(course)
    return items


def is_recent(item: dict, days: int) -> bool:
    ct = item.get("creation_time")
    if not ct or days <= 0:
        return False
    created = datetime.fromisoformat(ct.replace("Z", "+00:00"))
    return created >= datetime.now(timezone.utc) - timedelta(days=days)


def search_live(query: str, limit: int = 10) -> list[dict]:
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    scored = []
    for it in fetch_all_items():
        hay = f"{it['course_name']} {it['title']} {it['description']}".lower()
        score = sum(hay.count(w) for w in words) if words else 1
        if score:
            scored.append((score, it))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{k: it[k] for k in ("item_id", "course_name", "item_type", "title", "due_date", "alternate_link")}
            | {"description": (it["description"] or "")[:1500],
               "attachments": [m.get("title") for m in it["materials"]]}
            for _, it in scored[:limit]]


# ------------------------------------------------------------------ drive download
def _safe(name: str) -> str:
    return re.sub(r"[^\w.\- ]+", "_", name or "file")[:120]


def download_drive_file(file_id: str) -> Path | None:
    svc = drive()
    meta = svc.files().get(fileId=file_id, fields="id,name,mimeType,size", supportsAllDrives=True).execute()
    mime, name = meta["mimeType"], meta["name"]
    if mime in GOOGLE_EXPORTS:
        request = svc.files().export_media(fileId=file_id, mimeType=GOOGLE_EXPORTS[mime])
        name = Path(name).stem + ".pdf"
    elif mime.startswith("application/vnd.google-apps"):
        log.info("Skipping unsupported Google type %s (%s)", mime, name)
        return None
    else:
        request = svc.files().get_media(fileId=file_id, supportsAllDrives=True)
    path = config.DOWNLOAD_DIR / f"{file_id}_{_safe(name)}"
    with io.FileIO(path, "wb") as fh:
        dl = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk()
    return path


# ------------------------------------------------------------------ turn-in helpers
def _turnin_folder_id() -> str:
    import database  # local import: database doesn't depend on this module

    svc = drive()
    cached = database.get_state("turnin_folder_id")
    if cached:
        try:
            meta = svc.files().get(fileId=cached, fields="id,trashed").execute()
            if not meta.get("trashed"):
                return cached
        except HttpError:
            pass
    folder = svc.files().create(
        body={"name": config.TURNIN_FOLDER, "mimeType": "application/vnd.google-apps.folder"},
        fields="id").execute()
    database.set_state("turnin_folder_id", folder["id"])
    return folder["id"]


def upload_to_drive(path: Path, name: str | None = None) -> dict:
    """Upload a file into the 'Olivander turn-ins' Drive folder. Returns {id, name, webViewLink}."""
    name = name or path.name
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    media = MediaFileUpload(str(path), mimetype=mime, resumable=False)
    return drive().files().create(
        body={"name": name, "parents": [_turnin_folder_id()]},
        media_body=media, fields="id,name,webViewLink").execute()


def find_assignment(query: str, limit: int = 5) -> list[dict]:
    """Indexed assignments matching `query`, open (no due date / not yet due) ones first."""
    import database

    words = re.findall(r"[a-z0-9]+", query.lower())
    if not words:
        return []
    seen, items = set(), []
    for q in [query, *words]:  # whole phrase first, then each word, to widen the candidate pool
        for i in database.search_items(q, limit=25):
            if i.get("item_type") == "courseWork" and i["item_id"] not in seen:
                seen.add(i["item_id"]); items.append(i)

    def score(i: dict) -> int:
        title = set(re.findall(r"[a-z0-9]+", (i.get("title") or "").lower()))
        course = set(re.findall(r"[a-z0-9]+", (i.get("course_name") or "").lower()))
        return sum(2 if w in title else 1 if w in course else 0 for w in words)

    now = datetime.now(timezone.utc).isoformat()[:10]
    scored = sorted(((score(i), i) for i in items),
                    key=lambda t: (-t[0], 0 if not t[1].get("due_date") or t[1]["due_date"][:10] >= now else 1))
    if not scored or scored[0][0] == 0:
        return []
    best = scored[0][0]
    # Only the top-scoring tier: one result means a confident match, several means "ask which".
    return [i for sc, i in scored if sc == best][:limit]


# ------------------------------------------------------------------ extraction
def extract_file(path: Path) -> tuple[str, list[dict]]:
    """Return (plain text, model-ready parts). Parts are dicts {name, mime, data: bytes}."""
    mime = mimetypes.guess_type(path.name)[0] or ""
    suffix = path.suffix.lower()
    data = path.read_bytes()

    if suffix == ".pdf" or mime == "application/pdf":
        doc = pymupdf.open(stream=data, filetype="pdf")
        texts, sparse_pages = [], []
        for i, page in enumerate(doc):
            t = page.get_text().strip()
            texts.append(f"--- Page {i + 1} ---\n{t}")
            if len(t) < 200:
                sparse_pages.append(i)
        text = "\n\n".join(texts)
        if len(data) <= MAX_INLINE_PDF_BYTES:
            # Both GPT and Gemini read PDFs natively (text + page images).
            parts = [{"name": path.name, "mime": "application/pdf", "data": data}]
        else:
            parts = []
            for i in range(min(len(doc), MAX_RENDER_PAGES)):
                png = doc[i].get_pixmap(dpi=150).tobytes("png")
                parts.append({"name": f"{path.stem}_p{i + 1}.png", "mime": "image/png", "data": png})
        doc.close()
        return text, parts

    if suffix == ".docx" or mime == DOCX_MIME:
        import docx
        d = docx.Document(io.BytesIO(data))
        lines = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                lines.append(" | ".join(c.text for c in row.cells))
        return "\n".join(lines), []

    if mime.startswith("image/") or suffix in {".png", ".jpg", ".jpeg", ".webp", ".heic"}:
        if suffix == ".heic" or mime not in {"image/png", "image/jpeg", "image/webp"}:
            pix = pymupdf.Pixmap(data)  # normalise odd formats to PNG
            data, mime = pix.tobytes("png"), "image/png"
        return "", [{"name": path.name, "mime": mime, "data": data}]

    if mime.startswith("text/") or suffix in {".txt", ".py", ".c", ".cpp", ".java", ".md", ".csv"}:
        return data.decode("utf-8", errors="replace"), []

    log.info("No extractor for %s", path.name)
    return "", []


def gather_attachments(item: dict) -> tuple[str, list[dict]]:
    """Download all Drive attachments for an item; return combined text and parts."""
    texts, parts = [], []
    for m in item.get("materials", []):
        if m["kind"] == "drive" and m.get("id"):
            try:
                p = download_drive_file(m["id"])
                if p:
                    t, ps = extract_file(p)
                    if t:
                        texts.append(f"=== Attachment: {m.get('title')} ===\n{t}")
                    parts += ps
            except Exception as e:  # noqa: BLE001
                log.warning("Attachment %s failed: %s", m.get("title"), e)
                texts.append(f"=== Attachment {m.get('title')} could not be downloaded ===")
        elif m.get("url"):
            texts.append(f"=== Linked {m['kind']}: {m.get('title')} — {m['url']} ===")
    return "\n\n".join(texts), parts
