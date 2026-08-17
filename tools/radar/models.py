"""Shared data contract for Radar.

Two types flow through the whole pipeline: a Posting is what an ATS gave us,
normalized across providers; a Candidate is a Posting that survived filtering,
carrying whatever scoring has been applied so far.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Posting:
    """One job posting as returned by an ATS, normalized across providers."""

    ats: str
    company: str
    job_id: str
    title: str
    location: str
    url: str
    description: str = ""
    posted_at: str = ""

    @property
    def key(self) -> str:
        """Stable dedupe key. Namespaced by ATS so job ids cannot collide."""
        return f"{self.ats}:{self.company}:{self.job_id}"


@dataclass
class Candidate:
    """A posting that passed the filters, plus its score and reasoning."""

    posting: Posting
    family: str
    score: int | None = None
    dimensions: dict[str, int] = field(default_factory=dict)
    rationale: tuple[str, ...] = ()
    resume_baseline: str = ""
    sponsors: bool = False
    requires_visa: bool = False
    scored_by: str = "deterministic"
    # Set by the gates in radar/integrity.py. A quarantined candidate never
    # reaches the model; the rest record what happened once it got there, so
    # the briefing can show why a rationale is thinner or more suspect than it
    # looks rather than presenting every score as equally earned.
    quarantine_reason: str = ""
    review_flags: tuple[str, ...] = ()
    attribution_rejects: int = 0
    # Keys of postings folded into this one, and — on the copies that lost —
    # the key they folded into. Company matching is deliberately loose, so a
    # wrong collapse has to stay visible and recoverable rather than silently
    # hiding a role.
    duplicate_keys: tuple[str, ...] = ()
    collapsed_into: str = ""
