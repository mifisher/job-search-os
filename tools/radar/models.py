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
