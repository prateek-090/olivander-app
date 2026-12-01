"""Solve pipeline: Gemini solves -> independent Gemini examiner reviews -> Gemini revises, until approved."""
from __future__ import annotations

import json
import logging
import traceback
from dataclasses import dataclass, field

from google.genai import types
from pydantic import BaseModel

import config
import llm

log = logging.getLogger("solver")

SOLVER_INSTRUCTIONS = """You are an expert university tutor solving assignments for a KIIT (Kalinga Institute of
Industrial Technology) B.Tech student. Produce COMPLETE, CORRECT solutions in Markdown.

Rules:
- Solve EVERY question/sub-question in order. Restate each as a "## Q<n>" heading with a one-line summary.
- Theory/maths/numericals: step-by-step working that a student can copy by hand onto A4 sheets.
  Short lines, one step per line, state formulas before substituting, box final answers as **Answer: ...**.
  Write maths in plain readable notation (x^2, sqrt(), ∫, Σ, →) — NOT LaTeX.
- Programming: a fenced code block with the language tag, well-commented, complete and runnable,
  followed by "Sample Input" and "Sample Output" blocks and a 2-3 line explanation.
- Diagrams: describe exactly what to draw (labelled) in a short bullet list.
- No filler, no disclaimers, no questions back to the user.
- If the material contains no questions (pure notice/announcement), reply with a concise
  "## Summary" of what the student must know or do, including any dates."""

REVIEW_INSTRUCTIONS = """You are a strict examiner checking a solution written by a student/tutor. You did NOT write it — be sceptical.
Independently verify every step, calculation, unit, final answer, code correctness (compile/logic/
edge cases/sample output) and whether every question in the material was answered.
Only report REAL errors or omissions — not style preferences. If everything is correct,
return verdict CORRECT with an empty error list."""

REVISE_TEMPLATE = """A reviewer checked your solution and found these problems:

{errors}

Re-verify each point carefully. Fix the genuine errors (if a reviewer point is itself wrong, keep
your version and add a one-line note "Reviewer note checked: ..." under that question).
Output the COMPLETE corrected solution in the same Markdown format — not just the diff."""


class ReviewError(BaseModel):
    location: str
    problem: str
    fix: str


class Review(BaseModel):
    verdict: str  # "CORRECT" | "HAS_ERRORS"
    errors: list[ReviewError]


@dataclass
class Solution:
    markdown: str
    rounds: int = 0
    verified: bool = False
    solver: str = ""
    reviewer: str = ""
    unresolved: list[dict] = field(default_factory=list)

    @property
    def status_line(self) -> str:
        if self.verified:
            return f"✅ Self-verified by Gemini in {self.rounds} round(s)"
        if self.unresolved:
            return f"⚠ {len(self.unresolved)} unresolved reviewer note(s) after {self.rounds} round(s)"
        return "⚠ Unverified (reviewer unavailable)"

    def full_markdown(self) -> str:
        md = self.markdown.strip()
        if self.unresolved:
            md += "\n\n## ⚠ Unresolved reviewer notes\n" + "\n".join(
                f"- **{e.get('location', '')}**: {e.get('problem', '')} → {e.get('fix', '')}" for e in self.unresolved)
        return md


def _task_text(meta: dict, text: str) -> str:
    return (
        f"Course: {meta.get('course_name', '')}\nTitle: {meta.get('title', '')}\n"
        f"Due: {meta.get('due_date') or 'not specified'}\n\n"
        f"Instructions / post text:\n{meta.get('description') or '(none)'}\n\n"
        f"Extracted attachment text (attached files are also provided directly):\n{text[:150_000] or '(none)'}"
    )


def _review(task: str, files: list[dict], answer: str) -> tuple[Review, str]:
    contents = [*llm.gemini_parts(files),
                f"=== ASSIGNMENT MATERIAL ===\n{task}\n\n=== SOLUTION TO CHECK ===\n{answer}"]
    cfg = types.GenerateContentConfig(system_instruction=REVIEW_INSTRUCTIONS,
                                      response_mime_type="application/json",
                                      response_schema=Review, temperature=0.1)
    text, model, resp = llm.gemini_generate(contents, cfg, config.GEMINI_SOLVE_MODELS)
    try:
        parsed = getattr(resp, "parsed", None)
        review = parsed if isinstance(parsed, Review) else Review.model_validate(llm.parse_json_loose(text))
    except Exception:
        log.error("Could not parse review JSON from %s:\n%s\nRaw text: %s", model, traceback.format_exc(), text[:4000])
        raise
    if review.verdict.upper() != "CORRECT" and not review.errors:
        review.verdict = "CORRECT"
    return review, model


def _gemini_solve(task: str, files: list[dict], history: list | None = None) -> tuple[str, str]:
    """Solve (or revise, when history is given) with Gemini. Returns (markdown, model_used)."""
    cfg = types.GenerateContentConfig(system_instruction=SOLVER_INSTRUCTIONS, temperature=0.2)
    contents = history or [types.Content(role="user", parts=[*llm.gemini_parts(files), types.Part.from_text(text=task)])]
    text, model, _ = llm.gemini_generate(contents, cfg, config.GEMINI_SOLVE_MODELS)
    return text, model


def solve(meta: dict, text: str, files: list[dict]) -> Solution:
    """Gemini solves -> a fresh Gemini 'examiner' call reviews -> Gemini revises, until approved."""
    task = _task_text(meta, text)
    first_turn = types.Content(role="user", parts=[*llm.gemini_parts(files), types.Part.from_text(text=task)])
    answer, model = _gemini_solve(task, files, [first_turn])
    sol = Solution(markdown=answer, solver=model)
    history = [first_turn, types.Content(role="model", parts=[types.Part.from_text(text=answer)])]

    for rnd in range(1, max(1, config.MAX_REVIEW_ROUNDS) + 1):
        sol.rounds = rnd
        try:
            review, sol.reviewer = _review(task, files, sol.markdown)
        except Exception as e:  # noqa: BLE001
            log.error("Gemini review failed: %s", str(e)[:200])
            return sol  # unverified
        log.info("Review round %d: %s (%d errors)", rnd, review.verdict, len(review.errors))
        if review.verdict.upper() == "CORRECT":
            sol.verified, sol.unresolved = True, []
            return sol
        sol.unresolved = [e.model_dump() for e in review.errors]
        if rnd == config.MAX_REVIEW_ROUNDS:
            break
        errors = "\n".join(f"{i}. [{e.location}] {e.problem} — suggested fix: {e.fix}"
                           for i, e in enumerate(review.errors, 1))
        history.append(types.Content(role="user", parts=[types.Part.from_text(text=REVISE_TEMPLATE.format(errors=errors))]))
        try:
            revised, _ = _gemini_solve(task, files, history)
        except Exception as e:  # noqa: BLE001
            log.error("Gemini revise failed: %s", str(e)[:200])
            break
        if revised:
            sol.markdown = revised
            history.append(types.Content(role="model", parts=[types.Part.from_text(text=revised)]))
    return sol


def solution_meta_json(sol: Solution) -> str:
    return json.dumps({"rounds": sol.rounds, "verified": sol.verified, "solver": sol.solver,
                       "reviewer": sol.reviewer, "unresolved": sol.unresolved})
