"""Deterministic title and geography filtering.

Runs before any model call, so it must be cheap and predictable. Everything
this rejects costs nothing; everything it passes may cost a scoring call.

Nothing here is hardcoded to a particular person's search — the location
tiers, role families, and exclusions all come from radar.config.yml.

Location scoring is remote-first by default: a remote role you can legally
take outranks an on-site role in your home city, and a role in a country you
cannot work in without sponsorship ranks below both. A posting reading
"Canada (Remote)" means remote *within* Canada and still requires local work
rights, which is why it does not score as remote.
"""

from __future__ import annotations

import re

from radar.config import RadarConfig
from radar.models import Posting

# Tiers. See radar.config.yml for what feeds each one.
TIER_REMOTE_WORKABLE = 10
TIER_HOME_ONSITE = 8
TIER_RELOCATION = 6
TIER_REMOTE_BLOCKED = 4
TIER_INTERNATIONAL_ONSITE = 3
TIER_REJECT = 0

SPONSORSHIP_BONUS = 3

# Employers rarely state visa policy in a posting, and "sponsor" far more often
# means an executive or partnership sponsor. These patterns are deliberately
# narrow so the flag carries information instead of firing on every posting.
SPONSORSHIP_OFFERED = re.compile(
    r"(visa sponsorship|sponsor(ship)? (is )?(available|provided|offered)"
    r"|we sponsor|will sponsor|able to sponsor|offer(s|ing)? sponsorship"
    r"|work (permit|visa) support|relocation (assistance|support|package)"
    r"|immigration support)",
    re.I,
)
SPONSORSHIP_REFUSED = re.compile(
    r"(cannot sponsor|do(es)? not (currently )?(offer |provide )?sponsor"
    r"|no visa sponsorship|unable to sponsor|not able to sponsor"
    r"|must (already )?(have|possess) .{0,30}(work authorization|right to work))",
    re.I,
)


def _alternation(terms) -> str:
    return "|".join(re.escape(t.strip()) for t in terms if t.strip())


class Filters:
    """Compiled matchers for one configuration."""

    def __init__(self, config: RadarConfig):
        self.config = config

        excl = _alternation(config.exclude_titles)
        self.exclude = re.compile(rf"\b({excl})\b", re.I) if excl else None

        self.families = []
        for family in config.families:
            direct = _alternation(family.titles)
            guarded = _alternation(family.guarded_titles)
            context = _alternation(family.requires_context)
            self.families.append((
                family,
                re.compile(rf"({direct})", re.I) if direct else None,
                re.compile(rf"({guarded})", re.I) if guarded else None,
                re.compile(rf"\b({context})\b", re.I) if context else None,
            ))

        scope = _alternation(config.remote_scope)
        # "Remote - US", "US Remote", "United States (Remote)", "Remote, US".
        self.remote_workable = re.compile(
            rf"(remote\s*[-–—,(]*\s*({scope})\b"
            rf"|\b({scope})\s*[-–—,(]*\s*remote"
            rf"|(fully|100%)\s*remote"
            rf"|remote\s*\(?\s*(global|worldwide|anywhere))",
            re.I,
        ) if scope else None

        intl = _alternation(config.international)
        self.remote_blocked = re.compile(
            rf"(({intl})\s*\(\s*remote\s*\)"
            rf"|remote\s*[-–—,]?\s*({intl})\b"
            rf"|\b({intl}),?\s*remote)",
            re.I,
        ) if intl else None
        self.international = re.compile(rf"\b({intl})\b", re.I) if intl else None

        home = _alternation(config.home_metro)
        self.home = re.compile(rf"\b({home})\b", re.I) if home else None

        reloc = _alternation(config.relocation_metros)
        self.relocation = re.compile(rf"\b({reloc})\b", re.I) if reloc else None

    # ── Titles ──────────────────────────────────────────────────────

    def classify(self, posting: Posting) -> str | None:
        """Return the role family name, or None if the title is not a target.

        Families are checked in config order, so the more specific family
        should be listed first.
        """
        title = posting.title or ""
        if self.exclude and self.exclude.search(title):
            return None

        for family, direct, guarded, context in self.families:
            if direct and direct.search(title):
                return family.name
            # A guarded title only counts with explicit context in the title
            # itself. A JD that mentions AI once is not enough to make a
            # generic transformation role a fit.
            if guarded and guarded.search(title) and context and context.search(title):
                return family.name
        return None

    # ── Locations ───────────────────────────────────────────────────

    def location_tier(self, location: str) -> int:
        """Score a location. Multi-location postings take the best tier."""
        text = location or ""
        if self.remote_workable and self.remote_workable.search(text):
            return TIER_REMOTE_WORKABLE
        if self.home and self.home.search(text):
            return TIER_HOME_ONSITE
        if self.relocation and self.relocation.search(text):
            return TIER_RELOCATION
        if self.remote_blocked and self.remote_blocked.search(text):
            return TIER_REMOTE_BLOCKED
        if self.international and self.international.search(text):
            return TIER_INTERNATIONAL_ONSITE
        return TIER_REJECT

    def requires_visa(self, location: str) -> bool:
        """True when taking the role would need authorization you do not have."""
        return self.location_tier(location) in (
            TIER_REMOTE_BLOCKED, TIER_INTERNATIONAL_ONSITE)

    def location_fit(self, location: str, description: str = "") -> tuple[int, bool]:
        """Final location score plus whether the employer states it sponsors.

        The bonus applies only where it changes a decision — on roles you
        could not otherwise take.
        """
        tier = self.location_tier(location)
        if not self.requires_visa(location):
            return tier, False
        if sponsorship_signal(description) is True:
            return min(10, tier + SPONSORSHIP_BONUS), True
        return tier, False


def sponsorship_signal(description: str) -> bool | None:
    """True if the posting offers sponsorship, False if it rules it out, None if silent.

    An explicit refusal beats an offer: postings that mention relocation support
    and then rule out visa sponsorship are common, and the refusal is the
    operative fact.
    """
    text = description or ""
    if not text:
        return None
    if SPONSORSHIP_REFUSED.search(text):
        return False
    if SPONSORSHIP_OFFERED.search(text):
        return True
    return None
