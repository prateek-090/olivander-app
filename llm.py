"""Gemini wrapper: google-genai SDK on /v1beta, key sent via x-goog-api-key, model fallback + defensive parsing.

Retry policy (per model, walking the given chain, e.g. config.GEMINI_SOLVE_MODELS / GEMINI_CHAT_MODELS):
  * 429 (rate limit / quota)          -> next model now; skip this model until Google's "retry in" time passes
  * 503 / 500 / 504 (overloaded)      -> next model now; skip this model for a few minutes
  * models in a cool-down are skipped, so a busy/exhausted model costs nothing on later requests
  * 404 (model not available to key)  -> next model immediately
  * empty / blocked response          -> next model
  * anything else (400, 401, 403...)  -> raise (config problem; fallback won't help)
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
import traceback

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

import config

log = logging.getLogger("llm")

API_BASE = "https://generativelanguage.googleapis.com"
API_VERSION = "v1beta"

_gemini: genai.Client | None = None


class GeminiResponseError(RuntimeError):
    """A 200 OK that carried no usable answer (no candidates, blocked, empty)."""


def gemini() -> genai.Client:
    """SDK client. With api_key set, google-genai authenticates with the `x-goog-api-key` header,
    which works for both legacy `AIza...` keys and the new `AQ.` auth keys (no prefix assumptions)."""
    global _gemini
    if _gemini is None:
        if not config.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not set")
        _gemini = genai.Client(api_key=config.GEMINI_API_KEY,
                               http_options=types.HttpOptions(api_version=API_VERSION, timeout=300_000))
    return _gemini


# ------------------------------------------------------------------ errors
def _status(e: Exception) -> int | None:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if isinstance(code, int):
        return code
    m = re.match(r"\s*(\d{3})\b", str(e))
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ response parsing
def response_text(resp, model: str) -> str:
    """Return the answer text, or raise GeminiResponseError with the raw payload logged."""
    cands = getattr(resp, "candidates", None) or []
    if not cands:
        fb = getattr(resp, "prompt_feedback", None)
        _log_raw(resp, model, f"no candidates (prompt_feedback={fb})")
        raise GeminiResponseError(f"{model}: no candidates (prompt_feedback={fb})")
    cand = cands[0]
    finish = getattr(cand.finish_reason, "name", str(cand.finish_reason or ""))
    parts = (cand.content.parts if cand.content and cand.content.parts else []) or []
    text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()
    if finish and finish not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
        if text and finish == "MAX_TOKENS":
            log.warning("%s hit MAX_TOKENS — answer may be truncated (%d chars kept)", model, len(text))
            return text
        _log_raw(resp, model, f"finishReason={finish}")
        raise GeminiResponseError(f"{model}: finishReason={finish}")
    if not text:
        _log_raw(resp, model, "empty text")
        raise GeminiResponseError(f"{model}: empty response text")
    return text


def _log_raw(resp, model: str, why: str) -> None:
    try:
        raw = resp.model_dump_json(exclude_none=True)[:4000]
    except Exception:  # noqa: BLE001
        raw = repr(resp)[:4000]
    log.error("Unusable Gemini response from %s (%s). Raw: %s", model, why, raw)


def parse_json_loose(text: str) -> dict:
    """json.loads that tolerates ```json fences and leading/trailing chatter."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json|JSON)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            return json.loads(t[start:end + 1])
        raise


# ------------------------------------------------------------------ generate with fallback
_cooldown: dict[str, float] = {}  # model -> monotonic time when it may be tried again
OVERLOAD_COOLDOWN = 180.0


def _retry_after(e: Exception) -> float:
    """Seconds Google asks us to wait (from 'retry in 13h36m4s' or retryDelay '42s'); default 60."""
    text = str(e)
    m = re.search(r"retry in ((?:\d+h)?(?:\d+m)?(?:[\d.]+s)?)", text, re.I)
    if m and m.group(1):
        h = re.search(r"(\d+)h", m.group(1)); mi = re.search(r"(\d+)m", m.group(1)); se = re.search(r"([\d.]+)s", m.group(1))
        return (int(h.group(1)) * 3600 if h else 0) + (int(mi.group(1)) * 60 if mi else 0) + \
            (float(se.group(1)) if se else 0)
    m = re.search(r"retryDelay'?\"?:\s*'?\"?([\d.]+)s", text)
    return float(m.group(1)) if m else 60.0


def _cool(model: str, seconds: float, why: str) -> None:
    _cooldown[model] = time.monotonic() + seconds
    log.warning("Gemini %s -> %s, skipping it for %s", model, why, f"{seconds / 60:.0f} min" if seconds >= 60 else f"{seconds:.0f}s")


def gemini_generate(contents, cfg: types.GenerateContentConfig | None = None,
                    models: list[str] | None = None) -> tuple[str, str, object]:
    """Returns (text, model_used, raw_response). Raises RuntimeError if every model fails."""
    chain = list(dict.fromkeys(models or [config.GEMINI_MODEL, *config.GEMINI_FALLBACK_MODELS]))
    now = time.monotonic()
    ready = [m for m in chain if _cooldown.get(m, 0) <= now]
    # If every model is cooling down, try the one that recovers soonest rather than failing outright.
    models = ready or sorted(chain, key=lambda m: _cooldown.get(m, 0))[:1]
    failures: list[str] = []
    for model in models:
        for attempt in (1, 2):
            try:
                resp = gemini().models.generate_content(model=model, contents=contents, config=cfg)
                return response_text(resp, model), model, resp
            except GeminiResponseError as e:
                failures.append(str(e))
                break  # blocked/empty: try the next model
            except genai_errors.APIError as e:
                code = _status(e)
                failures.append(f"{model}: {code}")
                if code == 429:
                    _cool(model, min(_retry_after(e), 24 * 3600), "429 quota")
                    break
                if code == 404:
                    _cool(model, 24 * 3600, "404 not available")
                    break
                if code in (500, 503, 504):
                    _cool(model, OVERLOAD_COOLDOWN, f"{code} overloaded")
                    break
                log.error("Gemini %s non-retryable error %s:\n%s", model, code, traceback.format_exc())
                raise
            except Exception:  # network errors etc.
                failures.append(f"{model}: {traceback.format_exc(limit=1).strip()}")
                log.error("Gemini %s unexpected error:\n%s", model, traceback.format_exc())
                if attempt == 1:
                    time.sleep(random.uniform(2, 4))
                    continue
                break
    raise RuntimeError("All Gemini models failed: " + "; ".join(failures))


def gemini_parts(files: list[dict]) -> list[types.Part]:
    return [types.Part.from_bytes(data=f["data"], mime_type=f["mime"]) for f in files]
