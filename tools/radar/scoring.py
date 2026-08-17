"""Model scoring for Radar candidates, via OpenRouter free models.

Design notes, all of them earned from benchmarking against live models on
2026-07-28 rather than assumed:

- **Structured output must be requested explicitly.** Without
  `response_format: {"type": "json_object"}` the nemotron models emit
  chain-of-thought prose and never reach the JSON — 0/3 parseable. With it,
  3/3. This is the single setting that makes free models usable here.
- **Reasoning tokens must be excluded.** Reasoning models otherwise spend the
  token budget thinking and get truncated mid-answer.
- **max_tokens must be generous.** At 900 the rationale truncated valid JSON
  mid-string, which looks exactly like a model failure and is not one.
- **No tool calling.** Plain JSON in the response body is markedly more
  reliable on free models and keeps the model swappable by config.

Measured on three real JDs: nemotron-3-super 3/3 at ~13s, gpt-oss-20b 3/3 at
~19s, nemotron-3-ultra 3/3 at ~48s. gemma-4-31b returned 429 on every attempt.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from radar.integrity import omission_flags, validate_attribution
from radar.models import Candidate

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

# Ordered by measured reliability-per-second, not by parameter count.
MODEL_CHAIN = (
    "nvidia/nemotron-3-super-120b-a12b:free",
    "openai/gpt-oss-20b:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
)

DIMENSION_NAMES = (
    "requirement_proof_match", "narrative_fit", "level_fit", "comp_fit",
    "location_fit", "interview_probability", "trajectory",
    "posting_legitimacy", "urgency", "warm_contact_strength",
)

# location_fit encodes your work-authorization reality and remote preference
# from radar.config.yml. The model cannot know either, and benchmarking showed
# it guessing wildly — 1 to 10 for the same role. The deterministic value wins.
MODEL_OWNED_DIMENSIONS = tuple(d for d in DIMENSION_NAMES if d != "location_fit")

DEFAULT_LIMIT = 40
# A free model that has not answered in a minute will not save this run.
# The chain has two more models behind it; move on.
REQUEST_TIMEOUT = 60
MAX_TOKENS = 3000
# OpenRouter allows 20 requests/minute on free models.
MIN_SECONDS_BETWEEN_CALLS = 3.5

# Wall-clock ceiling for the whole scoring pass. Free-model latency is not
# something we control — models degrade and rotate out without warning, and on
# 2026-07-28 the primary started returning empty responses within the hour,
# pushing every candidate onto slower fallbacks and stretching a run past 35
# minutes. Whatever is unscored when the budget runs out keeps its
# deterministic score and still appears in the briefing. A late briefing is
# worse than a partially-model-scored one.
DEFAULT_TIME_BUDGET_SECONDS = 900

# Trimmed from 6000/12000 after measuring: the extra context bought no
# discernible scoring quality and roughly doubled latency per call.
JD_CHAR_BUDGET = 4000
CONTEXT_CHAR_BUDGET = 6000

# Which files describe your background is configured in radar.config.yml
# under `scoring.context_files`.

PROMPT = """You are scoring a job posting against a candidate's background.

CANDIDATE BACKGROUND:
{context}
{ledger}
JOB POSTING:
Company: {company}
Title: {title}
Location: {location}
Description: {description}

Score each dimension 0-10, where 10 is a perfect match:
- requirement_proof_match: do the candidate's documented accomplishments prove the requirements?
- narrative_fit: does this role fit the arc of the candidate's career story?
- level_fit: is the seniority right - not a step down, not an unrealistic reach?
- comp_fit: does the stated or implied compensation match a senior/principal PM?
- interview_probability: realistically, would this candidate get a screen?
- trajectory: is this company and team on a trajectory worth joining?
- posting_legitimacy: does this read as a real, funded, currently-open role?
- urgency: does the posting suggest they are hiring now rather than pipelining?
- warm_contact_strength: any signal the candidate could reach someone inside?

Return ONLY a JSON object with exactly these keys and no others:
{{"requirement_proof_match": int, "narrative_fit": int, "level_fit": int,
"comp_fit": int, "interview_probability": int, "trajectory": int,
"posting_legitimacy": int, "urgency": int, "warm_contact_strength": int,
"rationale": ["sentence", "sentence"]{evidence_key}}}

rationale: 2-3 short sentences naming the single strongest fit signal and the
single biggest concern. Be specific to this posting - generic praise is useless.
{evidence_rule}"""

# Both blocks below are appended only when a ledger is configured, so a setup
# without one sends byte-for-byte the prompt it always did.
LEDGER_BLOCK = """
EVIDENCE LEDGER - the only career facts you may assert:
{entries}

Every claim you make about the candidate's past work must resolve to one
employer-and-claim pair in that ledger. Do not attribute an accomplishment to
an employer the ledger does not list it under, even when the pairing seems
obvious from the posting. An employer with no claims listed can only be named
as a place the candidate worked, never as proof of anything.
"""

EVIDENCE_KEY = ',\n"evidence": [{"employer": "name", "claim": "claim_name"}]'

EVIDENCE_RULE = """
evidence: one entry for every past employer your rationale names, using the
exact employer name and claim name from the ledger. If your rationale names an
employer you cannot support with a ledger claim, rewrite the rationale without
it. Do not list the hiring company above - only the candidate's past employers.
Write plain English in rationale; claim identifiers belong in evidence only."""


def load_context(repo_root: Path, context_files) -> str:
    """Read the candidate background once per run, not once per candidate."""
    parts = []
    for relative in context_files:
        path = Path(repo_root) / relative
        if path.exists():
            parts.append(path.read_text(encoding="utf-8"))
    return "\n\n".join(parts)[:CONTEXT_CHAR_BUDGET]


def render_ledger(ledger) -> str:
    """Format the evidence ledger for the prompt, one employer per line."""
    lines = []
    for name, allowed in ledger.employers.items():
        claims = ", ".join(sorted(allowed)) if allowed else "(nothing may be attributed)"
        lines.append(f"- {name}: {claims}")
    return LEDGER_BLOCK.format(entries="\n".join(lines))


def build_prompt(candidate: Candidate, context: str, ledger=None) -> str:
    posting = candidate.posting
    active = ledger is not None and ledger.enabled
    return PROMPT.format(
        context=context,
        ledger=render_ledger(ledger) if active else "",
        evidence_key=EVIDENCE_KEY if active else "",
        evidence_rule=EVIDENCE_RULE if active else "",
        company=posting.company,
        title=posting.title,
        location=posting.location,
        description=(posting.description or "(no description available)")[:JD_CHAR_BUDGET],
    )


def _extract_json_object(text: str) -> str | None:
    """Pull the first balanced JSON object out of a response.

    Handles a bare object, a ```json fence, and prose wrapped around either.
    """
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        return fenced.group(1)
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None  # truncated mid-object


class Parsed(NamedTuple):
    """A response that survived schema validation, not yet fact-checked."""

    dimensions: dict[str, int]
    rationale: tuple[str, ...]
    evidence: tuple[dict, ...]


def parse_response(text: str) -> Parsed | None:
    """Parse a model response into dimensions, rationale, and evidence.

    Returns None on anything untrustworthy so the caller can fall back to the
    deterministic score. Never raises.

    A missing `evidence` list parses to empty rather than failing here. The
    schema and the facts are separate concerns: this decides whether the
    response is well-formed, and validate_attribution decides whether it is
    true. An empty evidence list is well-formed, and gets rejected downstream
    the moment the prose names an employer it did not declare.
    """
    blob = _extract_json_object(text)
    if blob is None:
        return None
    try:
        payload = json.loads(blob)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None

    dimensions = {}
    for name in MODEL_OWNED_DIMENSIONS:
        if name not in payload:
            return None
        try:
            value = int(float(payload[name]))
        except (TypeError, ValueError):
            return None
        dimensions[name] = max(0, min(10, value))

    rationale = payload.get("rationale") or []
    if isinstance(rationale, str):
        rationale = [rationale]
    if not isinstance(rationale, list):
        rationale = []
    cleaned = tuple(str(item).strip() for item in rationale if str(item).strip())

    raw_evidence = payload.get("evidence") or []
    if not isinstance(raw_evidence, list):
        raw_evidence = []
    evidence = tuple(item for item in raw_evidence if isinstance(item, dict))
    return Parsed(dimensions=dimensions, rationale=cleaned, evidence=evidence)


def call_openrouter(model: str, prompt: str, api_key: str, opener=urllib.request.urlopen) -> str:
    """One completion request. Raises on transport or HTTP error."""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": MAX_TOKENS,
        # Both of these are load-bearing — see the module docstring.
        "response_format": {"type": "json_object"},
        "reasoning": {"exclude": True, "effort": "low"},
    }).encode("utf-8")
    request = urllib.request.Request(
        ENDPOINT,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "job-search-radar",
        },
        method="POST",
    )
    with opener(request, timeout=REQUEST_TIMEOUT) as response:
        payload = json.load(response)
    choices = payload.get("choices") or []
    if not choices:
        raise ValueError("openrouter: no choices in response")
    return (choices[0].get("message") or {}).get("content") or ""


def score_candidate(
    candidate: Candidate, context: str, api_key: str, *,
    models: Sequence[str] = MODEL_CHAIN, caller=call_openrouter, ledger=None,
) -> bool:
    """Score one candidate in place. Returns True if a model succeeded.

    Walks the model chain; on any failure — HTTP error, rate limit, unparseable
    response, or an unsupported career claim — it advances. If every model
    fails the candidate keeps its deterministic score untouched.

    An attribution violation is treated exactly like a parse failure. A fluent
    rationale crediting the candidate with work they did somewhere else is
    worse than no rationale at all, because it reads as evidence; rejecting it
    advances to the next model, which is a free reroll on different weights.
    """
    prompt = build_prompt(candidate, context, ledger)
    active = ledger is not None and ledger.enabled
    for model in models:
        try:
            text = caller(model, prompt, api_key)
        except Exception:
            continue
        parsed = parse_response(text)
        if parsed is None:
            continue
        if active:
            verdict = validate_attribution(
                parsed.evidence, parsed.rationale, ledger,
                subject_company=candidate.posting.company,
            )
            if not verdict.ok:
                candidate.attribution_rejects += 1
                continue
            candidate.review_flags = omission_flags(
                parsed.rationale, ledger, subject_title=candidate.posting.title,
            )
        # Deterministic location_fit always wins — see MODEL_OWNED_DIMENSIONS.
        merged = dict(candidate.dimensions)
        merged.update(parsed.dimensions)
        merged["location_fit"] = candidate.dimensions.get("location_fit", 0)
        candidate.dimensions = merged
        candidate.score = round((sum(merged.values()) / len(merged)) * 10)
        candidate.rationale = parsed.rationale
        candidate.scored_by = model
        return True
    return False


def score_candidates(
    candidates: Sequence[Candidate], context: str, api_key: str, *,
    limit: int = DEFAULT_LIMIT, models: Sequence[str] = MODEL_CHAIN,
    caller=call_openrouter, sleep=time.sleep, clock=time.monotonic,
    time_budget: float = DEFAULT_TIME_BUDGET_SECONDS, ledger=None,
) -> list[Candidate]:
    """Score the top `limit` candidates by deterministic score.

    Bounded twice over: by `limit`, which keeps a backfill inside the daily
    request allowance, and by `time_budget`, which keeps a bad free-model day
    from stretching the run indefinitely. Anything left unscored keeps its
    deterministic score and still appears in the briefing.
    """
    # Quarantined and collapsed candidates never reach a model. A scorer handed
    # a company of `UNAVAILABLE` still writes a confident paragraph about it,
    # and spending a call to get a fluent answer about an unidentifiable
    # employer buys a worse output than the deterministic score it replaces.
    ordered = sorted(
        (c for c in candidates if not c.quarantine_reason and not c.collapsed_into),
        key=lambda c: -(c.score or 0),
    )
    started = clock()
    for index, candidate in enumerate(ordered[:limit]):
        if time_budget and clock() - started >= time_budget:
            break
        if index:
            sleep(MIN_SECONDS_BETWEEN_CALLS)
        score_candidate(candidate, context, api_key, models=models, caller=caller,
                        ledger=ledger)
    return sorted(candidates, key=lambda c: (-(c.score or 0), c.posting.company, c.posting.title))
