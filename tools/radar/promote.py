"""Promote a Radar candidate into the existing job-search pipeline.

This is the seam between Radar and everything that already works. After
promotion the role is indistinguishable from one you entered by hand:
`pipeline`, `check`, `report`, `resume-manifest`, and the `generate-resume`
skill all operate on it unchanged.

The contract this module must hold: a file it writes passes
`job_search_os.verify_job_search` with zero errors.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

from radar.models import Candidate

COMPANIES_RELATIVE = Path("Companies")
REVIEW_WINDOW_DAYS = 7

# Resume baselines come from radar.config.yml (`resume_baseline` on each role
# family), so the labels here stay generic.
def _baseline_label(baseline: str) -> str:
    return (f"Baseline {baseline} — see Resumes/README.md for which resume that is"
            if baseline else "No baseline mapped for this role family")

# Company names come from external ATS APIs, so the filename is untrusted
# input. Strip anything that is not plainly a name, then collapse dot runs so
# no traversal segment can survive.
_UNSAFE = re.compile(r"[^A-Za-z0-9 .,&'()-]")
_DOT_RUN = re.compile(r"\.{2,}")


class PromoteError(Exception):
    """Raised when a candidate cannot be promoted. Message is user-facing."""


def company_filename(company: str) -> str:
    """Mirror the existing Companies/ naming: the display name, sanitized."""
    cleaned = _UNSAFE.sub("", company)
    cleaned = _DOT_RUN.sub(".", cleaned).strip(" .")
    return f"{cleaned or 'Unknown'}.md"


def _next_action_date(today: str) -> str:
    try:
        base = date.fromisoformat(today)
    except ValueError:
        base = date.today()
    return (base + timedelta(days=REVIEW_WINDOW_DAYS)).isoformat()


def render_company_file(candidate: Candidate, today: str) -> str:
    """Render a company note that satisfies the tracker's required frontmatter.

    `stage` and `size` are set to "unknown" rather than left blank: the
    verifier treats an empty value on an active record as an error, and Radar
    genuinely does not know them. They are flagged in the body for follow-up.
    """
    posting = candidate.posting
    baseline = _baseline_label(candidate.resume_baseline)
    visa = candidate.requires_visa

    lines = [
        "---",
        f"company: {posting.company}",
        "stage: unknown",
        "size: unknown",
        "status: prospect",
        f"role: {posting.title}",
        "priority: P2",
        "source: radar",
        "recruiter: —",
        "last_contact: —",
        f"next_action: Review the posting and decide whether to pursue; tailor {candidate.resume_baseline or 'B'} if yes",
        f"next_action_date: {_next_action_date(today)}",
        "resume_ref: ",
        "---",
        "",
        f"# {posting.company} — {posting.title}",
        "",
        "## Company Overview",
        "_Not yet researched — Radar surfaced this from the public job board._",
        "",
        "## Role Details",
        "",
        f"- **Location:** {posting.location}",
        f"- **JD:** {posting.url}",
        f"- **Source:** Radar ({posting.ats}), first seen {today}",
        f"- **Role family:** {candidate.family}",
    ]
    if posting.posted_at:
        lines.append(f"- **Posted:** {posting.posted_at}")
    lines.append("")

    if candidate.sponsors:
        lines.extend([
            "> ✅ The posting mentions visa sponsorship or relocation support.",
            "",
        ])
    elif visa:
        lines.extend([
            "> 🛂 This role is outside your stated work authorization and the posting says "
            "nothing about sponsorship — confirm before investing time.",
            "",
        ])

    lines.extend([
        "## Radar Score",
        "",
        f"**{candidate.score}** — scored by `{candidate.scored_by}`.",
        "",
    ])
    if candidate.dimensions:
        lines.extend([
            "| Dimension | Score |",
            "|-----------|-------|",
        ])
        lines.extend(f"| {name} | {value} |" for name, value in sorted(candidate.dimensions.items()))
        lines.append("")
    if candidate.rationale:
        lines.extend(["**Reasoning:**", ""])
        lines.extend(f"- {reason}" for reason in candidate.rationale)
        lines.extend([
            "",
            "_Model-generated from the JD. Directional, not verified — check the JD before "
            "relying on any specific claim._",
            "",
        ])

    lines.extend([
        "## Contacts",
        "",
        "| Name | Title | LinkedIn | Notes |",
        "|------|-------|----------|-------|",
        "| | | | |",
        "",
        "## Conversation Log",
        "",
        f"### {today} — Radar — automated discovery",
        "",
        "**Topics covered:**",
        f"- Surfaced by Radar from the {posting.ats} board and promoted for review.",
        "",
        "**Follow-ups:**",
        f"- [ ] Research the company and fill in stage/size — due {_next_action_date(today)}",
        "",
        "---",
        "",
        "## Resume Notes",
        "",
        f"Suggested baseline: **{baseline}**",
        "",
        "_Fill in themes, keywords, and angles after reading the JD._",
        "",
        "## Status Log",
        f"- {today}: Promoted from Radar as a prospect.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def promote(vault_root: Path, key: str, today: str) -> Path:
    """Write a company file for the candidate matching `key`.

    Raises PromoteError with an actionable message rather than writing
    something the tracker would reject.
    """
    from radar.store import STORE_RELATIVE, drop_candidate, find_candidate

    vault_root = Path(vault_root)
    store_path = vault_root / STORE_RELATIVE
    candidate = find_candidate(store_path, key)
    if candidate is None:
        raise PromoteError(
            f"no candidate with key {key!r}. Run `radar collect --write` first, "
            f"or check the key in the Radar/ day records."
        )

    # A quarantined role has no resolved employer, so promoting it would file a
    # pipeline entry under a placeholder name that the tracker then treats as a
    # real company for the rest of its life.
    if candidate.quarantine_reason:
        raise PromoteError(
            f"{key} is held for metadata review: {candidate.quarantine_reason}. "
            f"Resolve the posting by hand and add the company file yourself."
        )

    destination = vault_root / COMPANIES_RELATIVE / company_filename(candidate.posting.company)
    if destination.exists():
        raise PromoteError(
            f"{destination.relative_to(vault_root)} already exists. "
            f"Add this role to that file by hand rather than overwriting it."
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_company_file(candidate, today), encoding="utf-8")
    drop_candidate(store_path, key, today)
    regenerate_pipeline(vault_root)
    write_resume_manifest(vault_root, candidate.posting.company)
    return destination


def process_decisions(vault_root: Path, today: str) -> dict:
    """Act on every ticked Promote/Dismiss across all day records.

    Returns a summary. Idempotent: each handled tick is rewritten as plain text,
    so a second run finds nothing to do.
    """
    from radar import decisions as dec

    vault_root = Path(vault_root)
    radar_dir = vault_root / dec.RADAR_RELATIVE
    found = dec.dedupe(dec.find_decisions(radar_dir))

    promoted, dismissed, failed = [], [], []
    for decision in found:
        if decision.action == "promote":
            try:
                path = promote(vault_root, decision.key, today)
                label = path.stem
                dec.mark_done(decision.path, decision.key, "promote",
                              f"created `{path.relative_to(vault_root)}`")
                dec.clear_counterpart(decision.path, decision.key, keep="promote")
                promoted.append(label)
            except PromoteError as error:
                dec.mark_done(decision.path, decision.key, "promote", f"FAILED — {error}")
                failed.append(f"promote {decision.key}: {error}")
        else:
            try:
                label = dismiss(vault_root, decision.key, today)
                dec.mark_done(decision.path, decision.key, "dismiss", "removed from the queue")
                dec.clear_counterpart(decision.path, decision.key, keep="dismiss")
                dismissed.append(label)
            except PromoteError as error:
                dec.mark_done(decision.path, decision.key, "dismiss", f"FAILED — {error}")
                failed.append(f"dismiss {decision.key}: {error}")

    return {"promoted": promoted, "dismissed": dismissed, "failed": failed}


def dismiss(vault_root: Path, key: str, today: str) -> str:
    """Drop a candidate from the store without writing a company file."""
    from radar.store import STORE_RELATIVE, drop_candidate, find_candidate

    vault_root = Path(vault_root)
    store_path = vault_root / STORE_RELATIVE
    candidate = find_candidate(store_path, key)
    if candidate is None:
        raise PromoteError(f"no candidate with key {key!r} in the store")
    drop_candidate(store_path, key, today)
    return f"{candidate.posting.company} — {candidate.posting.title}"


def find_by_company(vault_root: Path, query: str) -> list:
    """Resolve a company name to candidates, so nobody has to paste a UUID."""
    from radar.store import STORE_RELATIVE, load_candidates

    needle = query.strip().lower()
    matches = [
        c for c in load_candidates(Path(vault_root) / STORE_RELATIVE)
        if needle in c.posting.company.lower() or needle in c.posting.title.lower()
    ]
    return sorted(matches, key=lambda c: -(c.score or 0))


def write_resume_manifest(vault_root: Path, company_name: str) -> Path | None:
    """Generate the resume manifest for a freshly promoted company.

    This is the deterministic half of resume prep — the change list, keyed to
    the right baseline. It cannot create the Google Doc: that needs a
    duplicate-then-edit against the live baseline, which only an agent with
    Drive access can do (see Resumes/README.md). The manifest is what that
    agent then works from.
    """
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import job_search_os

    try:
        record = job_search_os._find_company(Path(vault_root), company_name)
    except Exception:
        return None
    content = job_search_os.render_resume_manifest(record)
    destination = (
        Path(vault_root)
        / "Resumes"
        / "Manifests"
        / f"{job_search_os._slug(record.company)}-{job_search_os._slug(record.role)}.md"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content, encoding="utf-8")
    return destination


def regenerate_pipeline(vault_root: Path) -> Path:
    """Rebuild PIPELINE.md so the promoted role shows up immediately.

    Without this, `check` reports pipeline drift the moment a role is
    promoted — the company file exists but the board does not list it.
    """
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import job_search_os

    path = Path(vault_root) / job_search_os.PIPELINE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        job_search_os.render_pipeline(job_search_os.load_companies(Path(vault_root))),
        encoding="utf-8",
    )
    return path
