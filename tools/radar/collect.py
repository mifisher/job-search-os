"""Orchestrates a Radar run: fetch every board, filter, dedupe, score.

Everything here is deterministic and free — public ATS endpoints, regex
filters, a seen-set. The optional model scoring pass in radar/scoring.py
replaces the dimension values produced by deterministic_score without
changing their shape, so the two remain directly comparable.
"""

from __future__ import annotations

import concurrent.futures
import re
import sys
from dataclasses import replace
from pathlib import Path

from radar.config import RadarConfig, enabled_companies, load_config
from radar.filters import Filters
from radar.integrity import collapse_duplicates, metadata_defect
from radar.models import Candidate, Posting
from radar.providers import DESCRIPTION_FETCHERS, fetch_company
from radar.seen import filter_unseen, load_seen, record_seen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_search_os  # noqa: E402

SEEN_RELATIVE = Path("data") / "radar-seen.tsv"
FETCH_CONCURRENCY = 10

# Companies at these statuses are already being worked; do not re-surface them.
SUPPRESSED_STATUSES = set(job_search_os.VALID_STATUSES) - job_search_os.INACTIVE_STATUSES

# Generic signal words for the deterministic pass. These only order candidates
# before the model sees them, so they need not be tuned per search.
IMPACT_KEYWORDS = ("ai", "agent", "platform", "customer", "enterprise",
                   "product", "analytics", "growth")
SENIOR_TITLES = ("head", "director", "principal", "staff", "lead", "vp", "vice president")


def _keyword_score(text: str, keywords) -> int:
    hits = sum(1 for keyword in keywords if keyword in text)
    return min(10, round((hits / max(1, len(keywords))) * 14))


def _level_score(title: str) -> int:
    lowered = title.lower()
    if any(term in lowered for term in SENIOR_TITLES):
        return 10
    if "senior" in lowered or lowered.startswith("sr"):
        return 8
    if "manager" in lowered or "product" in lowered:
        return 6
    return 3


def deterministic_score(posting: Posting, filters: Filters) -> tuple[int, dict[str, int], bool]:
    """Cheap rubric score using the same 10 dimensions as job_search_os.

    Neutral midpoints stand in for the dimensions that need pipeline context
    Radar does not have — a brand-new posting has no warm contact and no
    interview history.

    Returns (total, dimensions, employer_states_sponsorship).
    """
    text = f"{posting.title} {posting.description}".lower()
    fit, sponsors = filters.location_fit(posting.location, posting.description)
    dimensions = {
        "requirement_proof_match": _keyword_score(text, IMPACT_KEYWORDS),
        "narrative_fit": _keyword_score(text, IMPACT_KEYWORDS),
        "level_fit": _level_score(posting.title),
        "comp_fit": 9 if re.search(r"\$[0-9]{3}", text) else 4,
        "location_fit": fit,
        "interview_probability": 5,
        "trajectory": _keyword_score(text, IMPACT_KEYWORDS),
        "posting_legitimacy": 8 if posting.url else 4,
        "urgency": 6,
        "warm_contact_strength": 5,
    }
    total = round((sum(dimensions.values()) / len(dimensions)) * 10)
    return total, dimensions, sponsors


def _active_companies(repo_root: Path) -> set[str]:
    """Company names already being worked in the pipeline."""
    active = set()
    for record in job_search_os.load_companies(repo_root):
        if record.status in SUPPRESSED_STATUSES:
            active.add(record.company.strip().lower())
    return active


def fetch_all(entries, fetcher=fetch_company) -> tuple[list[Posting], list[str]]:
    """Fetch every board concurrently. Returns (postings, names that returned nothing)."""
    postings: list[Posting] = []
    empty: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(FETCH_CONCURRENCY) as pool:
        for entry, result in zip(entries, pool.map(fetcher, entries)):
            if result:
                postings.extend(result)
            else:
                empty.append(entry["name"])
    return postings, empty


def enrich_descriptions(matched, fetchers=None):
    """Fill in descriptions for providers whose list endpoint omits them.

    Workday is the case that needs this — its list endpoint returns titles and
    locations only. Runs after the seen-filter so a role's description is
    fetched once ever rather than on every run for the life of the posting.
    """
    fetchers = DESCRIPTION_FETCHERS if fetchers is None else fetchers
    needs = [(i, p) for i, (p, _) in enumerate(matched)
             if not p.description and p.ats in fetchers]
    if not needs:
        return matched

    enriched = list(matched)
    with concurrent.futures.ThreadPoolExecutor(FETCH_CONCURRENCY) as pool:
        results = pool.map(lambda item: fetchers[item[1].ats](item[1]), needs)
        for (index, posting), description in zip(needs, results):
            if description:
                family = enriched[index][1]
                enriched[index] = (replace(posting, description=description), family)
    return enriched


def collect(
    repo_root: Path,
    today: str,
    fetcher=fetch_company,
    record: bool = True,
    config: RadarConfig | None = None,
) -> list[Candidate]:
    """Run one full collection pass. Returns new candidates, best score first.

    `record=False` skips writing the seen-set, which is what a dry run needs:
    a preview must not consume the roles it previews.
    """
    repo_root = Path(repo_root)
    config = config or load_config(repo_root)
    filters = Filters(config)

    postings, _ = fetch_all(enabled_companies(config), fetcher)

    matched = []
    for posting in postings:
        family = filters.classify(posting)
        if family is None or filters.location_tier(posting.location) == 0:
            continue
        matched.append((posting, family))

    seen_path = repo_root / SEEN_RELATIVE
    seen = load_seen(seen_path)
    unseen_keys = {p.key for p in filter_unseen([p for p, _ in matched], seen)}
    matched = [(p, f) for p, f in matched if p.key in unseen_keys]

    matched = enrich_descriptions(matched)

    # Record before suppression so a pipeline company's roles are not
    # re-offered every day once that company later closes out.
    if record:
        record_seen(seen_path, [p for p, _ in matched], today)

    active = _active_companies(repo_root)
    candidates = []
    for posting, family in matched:
        if posting.company.strip().lower() in active:
            continue
        total, dimensions, sponsors = deterministic_score(posting, filters)
        candidates.append(Candidate(
            posting=posting,
            family=family,
            score=total,
            dimensions=dimensions,
            sponsors=sponsors,
            requires_visa=filters.requires_visa(posting.location),
            resume_baseline=config.baseline_for(family),
            quarantine_reason=metadata_defect(posting) or "",
        ))
    candidates.sort(key=lambda c: (-(c.score or 0), c.posting.company, c.posting.title))

    # Collapse last, on the sorted set, so the surviving copy is the best-scored
    # one. The seen-set cannot do this job: it keys on ats:company:job_id, and a
    # board that lists one role under three spellings of its employer produces
    # three keys that never collide.
    kept, dropped = collapse_duplicates(candidates)
    for duplicate in dropped:
        duplicate.candidate.collapsed_into = duplicate.kept_key
    # Losers stay in the run so the store keeps them and `promote --key` still
    # resolves one. Only the briefing hides them, which keeps a wrong collapse
    # a display decision rather than data loss.
    return kept + [d.candidate for d in dropped]
