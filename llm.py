"""Gemini wrapper: google-genai SDK on /v1beta, key sent via x-goog-api-key, model fallback + defensive parsing.

Retry policy (per model, walking GEMINI_MODEL -> GEMINI_FALLBACK_MODELS):
  * 429 (rate limit / quota)          -> no local retry, move to next model immediately
  * 503 / 500 / 504 (overloaded)      -> 1 retry after 2-4 s (jittered), then next model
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
def gemini_generate(contents, cfg: types.GenerateContentConfig | None = None) -> tuple[str, str, object]:
    """Returns (text, model_used, raw_response). Raises RuntimeError if every model fails."""
    models = list(dict.fromkeys([config.GEMINI_MODEL, *config.GEMINI_FALLBACK_MODELS]))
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
                if code == 429 or code == 404:
                    log.warning("Gemini %s -> %s, switching model", model, code)
                    break
                if code in (500, 503, 504) and attempt == 1:
                    delay = random.uniform(2, 4)
                    log.warning("Gemini %s -> %s, retrying once in %.1fs", model, code, delay)
                    time.sleep(delay)
                    continue
                if code in (500, 503, 504):
                    log.warning("Gemini %s -> %s again, switching model", model, code)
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
