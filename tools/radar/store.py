"""Persist scored candidates so `radar promote` can resolve a key later.

The briefing and INBOX are for humans; this is the machine-readable copy of
the same run. Without it, promoting a role would mean re-fetching the board
and re-scoring, which costs model calls and would not reproduce the same
numbers anyway.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from radar.models import Candidate, Posting

STORE_RELATIVE = Path("data") / "radar-candidates.json"


def _candidate_to_dict(candidate: Candidate) -> dict:
    posting = candidate.posting
    return {
        "key": posting.key,
        "ats": posting.ats,
        "company": posting.company,
        "job_id": posting.job_id,
        "title": posting.title,
        "location": posting.location,
        "url": posting.url,
        "posted_at": posting.posted_at,
        # The description is deliberately dropped: it is large, it is
        # recoverable from the JD link, and keeping it would put thousands of
        # lines of churn into every commit.
        "family": candidate.family,
        "score": candidate.score,
        "dimensions": candidate.dimensions,
        "rationale": list(candidate.rationale),
        "resume_baseline": candidate.resume_baseline,
        "sponsors": candidate.sponsors,
        "scored_by": candidate.scored_by,
        # Integrity state travels with the candidate: a role held for metadata
        # review must still be held when a later `promote` resolves this key.
        "quarantine_reason": candidate.quarantine_reason,
        "review_flags": list(candidate.review_flags),
        "attribution_rejects": candidate.attribution_rejects,
        "duplicate_keys": list(candidate.duplicate_keys),
        "collapsed_into": candidate.collapsed_into,
    }


def _candidate_from_dict(payload: dict) -> Candidate:
    posting = Posting(
        ats=payload.get("ats", ""),
        company=payload.get("company", ""),
        job_id=payload.get("job_id", ""),
        title=payload.get("title", ""),
        location=payload.get("location", ""),
        url=payload.get("url", ""),
        description="",
        posted_at=payload.get("posted_at", ""),
    )
    return Candidate(
        posting=posting,
        family=payload.get("family", ""),
        score=payload.get("score"),
        dimensions=dict(payload.get("dimensions") or {}),
        rationale=tuple(payload.get("rationale") or ()),
        resume_baseline=payload.get("resume_baseline", ""),
        sponsors=bool(payload.get("sponsors")),
        scored_by=payload.get("scored_by", "deterministic"),
        quarantine_reason=payload.get("quarantine_reason", ""),
        review_flags=tuple(payload.get("review_flags") or ()),
        attribution_rejects=int(payload.get("attribution_rejects") or 0),
        duplicate_keys=tuple(payload.get("duplicate_keys") or ()),
        collapsed_into=payload.get("collapsed_into", ""),
    )


def save_candidates(path: Path, candidates: Sequence[Candidate], today: str) -> None:
    """Replace the store outright. Use merge_candidates for normal runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated": today,
        "candidates": [_candidate_to_dict(c) for c in candidates],
    }
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def merge_candidates(path: Path, candidates: Sequence[Candidate], today: str) -> int:
    """Add this run's candidates to the store, keeping earlier ones.

    The store has to outlive a single run: a role you have not decided on
    yet must stay promotable days later. Replacing the store made every
    previous day's roles unreachable by `promote --key`, which is the bug this
    fixes. Existing entries win so a re-scored duplicate cannot clobber the
    reasoning already written into a day record.
    """
    existing = load_candidates(path)
    known = {c.posting.key for c in existing}
    added = [c for c in candidates if c.posting.key not in known]
    save_candidates(path, list(existing) + added, today)
    return len(added)


def load_candidates(path: Path) -> list[Candidate]:
    """Read the store. Missing or corrupt file yields an empty list."""
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    return [_candidate_from_dict(item) for item in payload.get("candidates") or []]


def find_candidate(path: Path, key: str) -> Candidate | None:
    for candidate in load_candidates(path):
        if candidate.posting.key == key:
            return candidate
    return None


def drop_candidate(path: Path, key: str, today: str) -> bool:
    """Remove a key from the store. Returns True if it was there."""
    candidates = load_candidates(path)
    remaining = [c for c in candidates if c.posting.key != key]
    if len(remaining) == len(candidates):
        return False
    save_candidates(path, remaining, today)
    return True
