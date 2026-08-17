from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import re
import sys
from typing import Iterable, Sequence
from urllib.parse import quote
from urllib.request import Request, urlopen


COMPANIES_DIR = Path("Companies")
PIPELINE_PATH = Path("PIPELINE.md")
REPORT_PATH = Path("job-search-os-report.md")
VALID_STATUSES = {
    "prospect",
    "outreach",
    "applied",
    "screen",
    "interview_scheduling",
    "recruiter",
    "interview",
    "waiting",
    "offer",
    "paused",
    "archived",
    "closed",
    "rejected",
    "withdrawn",
}
CLOSED_STATUSES = {"closed", "rejected", "withdrawn"}
ARCHIVE_STATUSES = {"archived"}
INACTIVE_STATUSES = CLOSED_STATUSES | ARCHIVE_STATUSES
VALID_PRIORITIES = {"P0", "P1", "P2", "P3"}
EMPTY_MARKERS = {"", "-", "—", "none", "n/a", "na", "null"}


@dataclass(frozen=True)
class FollowUp:
    task: str
    owner: str | None
    due: str | None
    source_line: str


@dataclass(frozen=True)
class CompanyRecord:
    path: Path
    rel_path: Path
    frontmatter: dict[str, str]
    body: str
    followups: tuple[FollowUp, ...] = field(default_factory=tuple)

    @property
    def company(self) -> str:
        return self.frontmatter.get("company", self.path.stem).strip()

    @property
    def role(self) -> str:
        return self.frontmatter.get("role", "").strip()

    @property
    def status(self) -> str:
        return self.frontmatter.get("status", "").strip()

    @property
    def priority(self) -> str:
        return self.frontmatter.get("priority", "").strip()

    @property
    def stage(self) -> str:
        return self.frontmatter.get("stage", "").strip()

    @property
    def size(self) -> str:
        return self.frontmatter.get("size", "").strip()

    @property
    def source(self) -> str:
        return self.frontmatter.get("source", "").strip()

    @property
    def recruiter(self) -> str:
        return self.frontmatter.get("recruiter", "").strip()

    @property
    def last_contact(self) -> str:
        return self.frontmatter.get("last_contact", "").strip()

    @property
    def next_action(self) -> str:
        return self.frontmatter.get("next_action", "").strip()

    @property
    def next_action_date(self) -> str:
        return self.frontmatter.get("next_action_date", "").strip()

    @property
    def resume_ref(self) -> str:
        return self.frontmatter.get("resume_ref", "").strip()

    @property
    def text(self) -> str:
        return f"{self.company}\n{self.role}\n{self.stage}\n{self.source}\n{self.recruiter}\n{self.next_action}\n{self.body}"

    @property
    def jd_urls(self) -> tuple[str, ...]:
        return tuple(sorted(set(re.findall(r"https?://[^\s)>\]]+", self.body))))


@dataclass(frozen=True)
class JobPosting:
    title: str
    company: str
    url: str
    text: str


@dataclass(frozen=True)
class ScoreResult:
    total: int
    recommendation: str
    dimensions: dict[str, int]
    rationale: tuple[str, ...]


@dataclass(frozen=True)
class RankedPosting:
    posting: JobPosting
    score: ScoreResult


@dataclass(frozen=True)
class Issue:
    level: str
    source: Path
    message: str


@dataclass(frozen=True)
class VerificationResult:
    issues: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not any(issue.level == "error" for issue in self.issues)


def load_companies(repo_root: Path) -> list[CompanyRecord]:
    root = repo_root.resolve()
    records: list[CompanyRecord] = []
    for path in sorted((root / COMPANIES_DIR).glob("*.md")):
        if path.name == "README.md" or path.name.startswith("."):
            continue
        text = path.read_text(encoding="utf-8")
        frontmatter, body = parse_frontmatter(text)
        if not frontmatter.get("company") and not frontmatter.get("role"):
            continue
        records.append(
            CompanyRecord(
                path=path,
                rel_path=path.relative_to(root),
                frontmatter=frontmatter,
                body=body,
                followups=tuple(extract_followups(body)),
            )
        )
    return records


def parse_frontmatter(markdown: str) -> tuple[dict[str, str], str]:
    lines = markdown.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, markdown
    frontmatter: dict[str, str] = {}
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return frontmatter, "\n".join(lines[index + 1 :]).strip()
        if ":" in line:
            key, value = line.split(":", 1)
            frontmatter[key.strip()] = value.strip()
    return {}, markdown


def extract_followups(markdown: str) -> list[FollowUp]:
    followups: list[FollowUp] = []
    for line in markdown.splitlines():
        stripped = line.strip()
        if not re.match(r"^- \[ \]\s+", stripped):
            continue
        raw_task = re.sub(r"^- \[ \]\s+", "", stripped).strip()
        parts = [part.strip() for part in re.split(r"\s+[—-]\s+", raw_task)]
        followups.append(
            FollowUp(
                task=parts[0],
                owner=parts[1] if len(parts) >= 2 and parts[1] else None,
                due=_normalize_due(parts[2]) if len(parts) >= 3 and parts[2] else None,
                source_line=stripped,
            )
        )
    return followups


# The rubric dimensions, named once so Radar scores the same ten things a
# hand-entered company record does and the two stay directly comparable.
DIMENSION_NAMES = (
    "requirement_proof_match", "narrative_fit", "level_fit", "comp_fit",
    "location_fit", "interview_probability", "trajectory",
    "posting_legitimacy", "urgency", "warm_contact_strength",
)


def score_opportunity(company: CompanyRecord) -> ScoreResult:
    text = company.text.lower()
    dimensions = {
        "requirement_proof_match": _keyword_score(text, ("ai", "agent", "deployment", "evaluation", "customer", "enterprise", "product", "analytics")),
        "narrative_fit": _keyword_score(text, ("platform", "adoption", "activation", "retention", "workflow", "operations", "growth")),
        "level_fit": _level_score(company.role.lower()),
        "comp_fit": _comp_score(text),
        "location_fit": _keyword_score(text, ("remote", "hybrid", "onsite", "us")),
        "interview_probability": _interview_probability_score(company),
        "trajectory": _keyword_score(text, ("growth", "series", "ai", "genai", "platform", "0-to-1", "scale")),
        "posting_legitimacy": _legitimacy_score(company),
        "urgency": _urgency_score(company),
        "warm_contact_strength": _keyword_score(text, ("referral", "warm", "inbound", "recruiter", "intro", "contact")),
    }
    total = round((sum(dimensions.values()) / len(dimensions)) * 10)
    recommendation = "go" if total >= 70 else "maybe" if total >= 50 else "skip"
    rationale = (
        f"Decision: {recommendation}.",
        "Strongest signals: " + ", ".join(f"{name}={value}" for name, value in sorted(dimensions.items(), key=lambda item: item[1], reverse=True)[:3]) + ".",
        f"Next action: {company.next_action or 'decide whether to pursue'}.",
    )
    return ScoreResult(total=total, recommendation=recommendation, dimensions=dimensions, rationale=rationale)


def rank_postings(postings: Iterable[JobPosting]) -> list[RankedPosting]:
    ranked: list[RankedPosting] = []
    for posting in postings:
        company = CompanyRecord(
            path=Path(f"{posting.company}.md"),
            rel_path=Path(f"{posting.company}.md"),
            frontmatter={
                "company": posting.company,
                "role": posting.title,
                "stage": "Unknown",
                "size": "unknown",
                "status": "prospect",
                "priority": "P2",
                "source": posting.url,
                "next_action": "Review posting and decide whether to pursue",
            },
            body=f"**JD:** {posting.url}\n\n{posting.text}",
        )
        ranked.append(RankedPosting(posting=posting, score=_normalize_posting_score(score_opportunity(company))))
    return sorted(ranked, key=lambda item: item.score.total, reverse=True)


def verify_job_search(repo_root: Path, *, today: str | None = None, check_links: bool = False) -> VerificationResult:
    root = repo_root.resolve()
    today_value = _parse_date(today) if today else date.today()
    issues: list[Issue] = []
    companies = load_companies(root)
    issues.extend(_verify_companies(companies, today_value))
    issues.extend(_verify_pipeline(root, companies))
    if check_links:
        issues.extend(_verify_liveness(companies))
    return VerificationResult(tuple(issues))


def render_pipeline(companies: Sequence[CompanyRecord]) -> str:
    lines = [
        "# Job Search Pipeline",
        "",
        "*Generated from company-file frontmatter by `python3 tools/job_search_os.py pipeline --write`.*",
        "",
        "| Company | Role | Stage | Size | Status | Last Contact | Next Action | Due |",
        "|---------|------|-------|------|--------|--------------|-------------|-----|",
    ]
    for company in sorted([item for item in companies if item.status not in INACTIVE_STATUSES], key=_pipeline_sort_key):
        lines.append(_pipeline_row(company))
    closed = sorted([item for item in companies if item.status in INACTIVE_STATUSES], key=lambda item: item.company.lower())
    if closed:
        lines.extend(["", "## Closed", "", "| Company | Role | Outcome | Closed | Notes |", "|---------|------|---------|--------|-------|"])
        for company in closed:
            lines.append(f"| {_company_link(company)} | {_cell(company.role)} | {_cell(company.status.title())} | {_cell(company.last_contact or '-')} | {_cell(company.next_action or '-')} |")
    return "\n".join(lines).rstrip() + "\n"


def render_report(companies: Sequence[CompanyRecord], *, verification: VerificationResult, today: str | None = None) -> str:
    today_value = _parse_date(today) if today else date.today()
    active = [company for company in companies if company.status not in INACTIVE_STATUSES]
    due = [
        company
        for company in active
        if _date_is_due(company.next_action_date, today_value)
        or any(_date_is_due(followup.due, today_value) for followup in company.followups)
    ]
    scored = sorted(((company, score_opportunity(company)) for company in active), key=lambda item: item[1].total, reverse=True)
    lines = ["# Job Search OS Report", "", f"*Generated: {today_value.isoformat()}*", "", "## Today", ""]
    lines.extend([f"- **{company.company}**: {company.next_action or 'Review next action'}" for company in due] or ["- No company-level action is due today."])
    lines.extend(["", "## Open Loops", ""])
    followup_lines = [f"- **{company.company}**: {followup.task} ({followup.due or 'no date'})" for company in active for followup in company.followups]
    lines.extend(followup_lines or ["- No open follow-up checkboxes found."])
    lines.extend(["", "## Opportunity Scores", "", "| Company | Role | Score | Decision |", "|---------|------|-------|----------|"])
    for company, score in scored:
        lines.append(f"| {_cell(company.company)} | {_cell(company.role)} | {score.total} | {score.recommendation} |")
    lines.extend(["", "## Funnel Analytics", ""])
    lines.extend(_render_counts("Status", _count_by(companies, lambda item: item.status)))
    lines.append("")
    lines.extend(_render_counts("Source", _count_by(companies, lambda item: item.source or "unknown")))
    lines.extend(["", "## Health Check", ""])
    lines.extend([f"- **{issue.level.upper()}** `{issue.source}`: {issue.message}" for issue in verification.issues] or ["- No verification issues found."])
    lines.extend(["", "## Portfolio Evidence", "", "- Demonstrates scoring, tracker validation, generated views, resume manifests, ATS scanning, and review-only drafting with fictional data."])
    return "\n".join(lines).rstrip() + "\n"


def render_resume_manifest(company: CompanyRecord) -> str:
    score = score_opportunity(company)
    lines = [
        f"# Resume Manifest - {company.company} - {company.role}",
        "",
        "External document remains the resume rendering surface. This manifest defines the edits to make after copying the approved baseline.",
        "",
        "## Baseline fork",
        "",
        f"- Recommended baseline: {resume_baseline_for(company)}",
        f"- Existing resume_ref: {company.resume_ref or 'not yet created'}",
        "",
        "## Scoring context",
        "",
        f"- Score: {score.total} ({score.recommendation})",
    ]
    lines.extend(f"- {reason}" for reason in score.rationale)
    lines.extend(["", "## Change manifest", "", "- Tune the summary toward the role's strongest proof requirements.", "- Reorder existing bullets before adding new claims.", "- Keep every metric traceable to the resume source material.", "", "## Formatting/readback check", "", "- Confirm the external document still fits the intended layout.", "- Read back changed sections before exporting.", "- Update `resume_ref` after the document is accepted."])
    return "\n".join(lines).rstrip() + "\n"


def render_application_draft(company: CompanyRecord) -> str:
    score = score_opportunity(company)
    lines = [
        f"# Application Draft - {company.company} - {company.role}",
        "",
        "**Review-only. Do not submit automatically.**",
        "",
        "Use the story bank and company note as sources. Do not invent metrics.",
        "",
        "## Why this role",
        "",
        f"I’m interested in {company.company} because the role combines {company.role}, customer impact, product judgment, and measurable execution.",
        "",
        "## Story bank prompts",
        "",
        "- Pull one story about ambiguous product discovery.",
        "- Pull one story about cross-functional execution.",
        "- Pull one story about learning from a missed goal or failed experiment.",
        "",
        "## Fit signals",
        "",
        f"- Score: {score.total} ({score.recommendation})",
    ]
    lines.extend(f"- {reason}" for reason in score.rationale)
    lines.extend(["", "## Human review checklist", "", "- Confirm every company-specific claim is accurate.", "- Confirm every metric exists in the source material.", "- Confirm no application, email, or form is submitted without explicit human action."])
    return "\n".join(lines).rstrip() + "\n"


def resume_baseline_for(company: CompanyRecord) -> str:
    text = company.text.lower()
    if any(term in text for term in ("deployment", "deployed", "technical", "enterprise", "ai platform")):
        return "Technical / AI baseline"
    return "General product baseline"


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.repo_root.resolve()
    run_date = getattr(args, "subcommand_date", None) or args.date
    if args.command == "check":
        result = verify_job_search(root, today=run_date, check_links=args.check_links)
        for issue in result.issues:
            stream = sys.stderr if issue.level == "error" else sys.stdout
            stream.write(f"{issue.level.upper()} {issue.source}: {issue.message}\n")
        return 0 if result.ok else 1
    if args.command == "pipeline":
        return _write_or_check(root / PIPELINE_PATH, render_pipeline(load_companies(root)), args)
    if args.command == "report":
        companies = load_companies(root)
        verification = verify_job_search(root, today=run_date, check_links=args.check_links)
        return _write_or_check(root / REPORT_PATH, render_report(companies, verification=verification, today=run_date), args)
    if args.command == "resume-manifest":
        company = _find_company(root, args.company)
        return _write_or_check(root / "Resumes" / "Manifests" / f"{_slug(company.company)}-{_slug(company.role)}.md", render_resume_manifest(company), args)
    if args.command == "application-draft":
        company = _find_company(root, args.company)
        return _write_or_check(root / "Applications" / f"{_slug(company.company)}-{_slug(company.role)}.md", render_application_draft(company), args)
    if args.command == "ats-scan":
        for item in rank_postings(_read_postings(args.postings)):
            sys.stdout.write(f"{item.score.total:03d} {item.score.recommendation.upper()} {item.posting.company} | {item.posting.title} | {item.posting.url}\n")
        return 0
    if args.command == "radar":
        return _run_radar(args, root, run_date)
    if args.command == "resume-fork":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import resume_fork

        argv_fork = ["--spec", str(args.spec), "--repo-root", str(root)]
        argv_fork += ["--folder-id", args.folder_id] if args.folder_id else []
        argv_fork += ["--dry-run"] if args.dry_run else ["--write"]
        return resume_fork.main(argv_fork)
    raise ValueError(args.command)


def _run_radar(args: argparse.Namespace, root: Path, run_date: str) -> int:
    """Radar subcommands. Imported lazily so the rest of the CLI never pays for them."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from radar.config import ConfigError, enabled_companies, load_config

    try:
        config = load_config(root)
    except ConfigError as error:
        sys.stderr.write(f"ERROR radar: {error}\n")
        return 1

    if args.radar_command == "verify":
        from radar.providers import fetch_company

        dead = []
        entries = enabled_companies(config)
        for entry in entries:
            count = len(fetch_company(entry))
            sys.stdout.write(
                f"{'ok  ' if count else 'DEAD'} {entry['name']:<24} "
                f"{entry['ats']}:{entry['slug']}  {count}\n")
            if not count:
                dead.append(entry["name"])
        sys.stdout.write(f"\n{len(entries) - len(dead)}/{len(entries)} boards live\n")
        if dead:
            sys.stderr.write(f"ERROR radar: dead boards: {', '.join(dead)}\n")
            return 1
        return 0

    if args.radar_command in {"promote", "dismiss"}:
        from radar.promote import PromoteError, dismiss, find_by_company, promote

        key = args.key
        if not key:
            if not args.company:
                sys.stderr.write("ERROR radar: pass --key or --company\n")
                return 1
            matches = find_by_company(root, args.company)
            if not matches:
                sys.stderr.write(f"ERROR radar: nothing in the store matches {args.company!r}\n")
                return 1
            if len(matches) > 1:
                sys.stderr.write(
                    f"ERROR radar: {args.company!r} matches {len(matches)} roles — be specific:\n")
                for candidate in matches:
                    sys.stderr.write(
                        f"  {candidate.score}  {candidate.posting.company} — "
                        f"{candidate.posting.title}  `{candidate.posting.key}`\n")
                return 1
            key = matches[0].posting.key
        try:
            if args.radar_command == "promote":
                path = promote(root, key, today=run_date)
                sys.stdout.write(
                    f"radar: created {path.relative_to(root)}\n"
                    f"radar: PIPELINE.md regenerated, resume manifest written\n")
            else:
                sys.stdout.write(f"radar: dismissed {dismiss(root, key, today=run_date)}\n")
        except PromoteError as error:
            sys.stderr.write(f"ERROR radar {args.radar_command}: {error}\n")
            return 1
        return 0

    if args.radar_command == "process":
        from radar.decisions import RADAR_RELATIVE, dedupe, find_decisions
        from radar.promote import process_decisions

        if not args.write:
            pending = dedupe(find_decisions(root / RADAR_RELATIVE))
            if not pending:
                sys.stdout.write("radar: no ticked Promote/Dismiss boxes found\n")
                return 0
            for decision in pending:
                sys.stdout.write(
                    f"  would {decision.action}: {decision.key}  ({decision.path.name})\n")
            sys.stdout.write(f"radar: {len(pending)} pending — rerun with --write to apply\n")
            return 0

        summary = process_decisions(root, today=run_date)
        for label in summary["promoted"]:
            sys.stdout.write(f"radar: promoted {label}\n")
        for label in summary["dismissed"]:
            sys.stdout.write(f"radar: dismissed {label}\n")
        for problem in summary["failed"]:
            sys.stderr.write(f"ERROR radar process: {problem}\n")
        if not any(summary.values()):
            sys.stdout.write("radar: no ticked Promote/Dismiss boxes found\n")
        return 1 if summary["failed"] else 0

    if args.radar_command == "notify":
        from radar.briefing import render_telegram
        from radar.store import STORE_RELATIVE, load_candidates

        day_path = root / "Radar" / f"{run_date}.md"
        if not day_path.exists():
            sys.stdout.write(f"Radar {run_date}: no new roles today.\n")
            return 0
        today_keys = set(re.findall(r"`([a-z]+:[^`]+)`", day_path.read_text(encoding="utf-8")))
        todays = [c for c in load_candidates(root / STORE_RELATIVE)
                  if c.posting.key in today_keys]
        sys.stdout.write(render_telegram(todays, today=run_date, day_url=args.url) + "\n")
        return 0

    from radar.briefing import render_day
    from radar.collect import collect

    candidates = collect(root, today=run_date, record=bool(args.write), config=config)

    if getattr(args, "score", False) and candidates:
        import os

        from radar.scoring import load_context, score_candidates

        api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            sys.stderr.write(
                "ERROR radar: --score needs OPENROUTER_API_KEY. "
                "Candidates keep their deterministic scores.\n")
        else:
            from radar.integrity import load_ledger

            limit = args.limit if args.limit is not None else config.limit
            ledger = load_ledger(config.evidence)
            candidates = score_candidates(
                candidates, load_context(root, config.context_files), api_key,
                limit=limit, models=tuple(config.models) or None,
                time_budget=config.time_budget, ledger=ledger)
            scoreable = [c for c in candidates
                         if not c.quarantine_reason and not c.collapsed_into]
            scored = sum(1 for c in candidates if c.scored_by != "deterministic")
            sys.stdout.write(f"radar: model-scored {scored}/{min(limit, len(scoreable))}\n")
            if ledger.enabled:
                rejects = sum(c.attribution_rejects for c in candidates)
                flagged = sum(1 for c in candidates if c.review_flags)
                sys.stdout.write(
                    f"radar: {rejects} response(s) rejected for attribution, "
                    f"{flagged} flagged for review\n")
            else:
                sys.stderr.write(
                    "WARNING radar: no `scoring.evidence` ledger configured — "
                    "career claims in rationales are unchecked.\n")

    exit_code = _write_or_check(
        root / "Radar" / f"{run_date}.md", render_day(candidates, today=run_date), args)

    if args.write:
        from radar.store import STORE_RELATIVE, merge_candidates

        merge_candidates(root / STORE_RELATIVE, candidates, today=run_date)

    sys.stdout.write(f"radar: {len(candidates)} new candidates\n")
    return exit_code


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Job Search OS automation.")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--date", default=date.today().isoformat())
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check")
    check.add_argument("--date", dest="subcommand_date")
    check.add_argument("--check-links", action="store_true")
    for name in ("pipeline", "report"):
        sub = subparsers.add_parser(name)
        _add_write_flags(sub)
        if name == "report":
            sub.add_argument("--date", dest="subcommand_date")
            sub.add_argument("--check-links", action="store_true")
    manifest = subparsers.add_parser("resume-manifest")
    manifest.add_argument("--company", required=True)
    _add_write_flags(manifest)
    draft = subparsers.add_parser("application-draft")
    draft.add_argument("--company", required=True)
    _add_write_flags(draft)
    radar_parser = subparsers.add_parser(
        "radar", help="Inbound discovery across public ATS job boards.")
    radar_sub = radar_parser.add_subparsers(dest="radar_command", required=True)

    radar_collect = radar_sub.add_parser("collect", help="Scan the company universe for new roles.")
    radar_collect.add_argument("--date", dest="subcommand_date")
    radar_collect.add_argument("--score", action="store_true",
                               help="Score with a model (needs OPENROUTER_API_KEY).")
    radar_collect.add_argument("--limit", type=int, default=None,
                               help="Max candidates to model-score. Defaults to the config value.")
    _add_write_flags(radar_collect)

    radar_sub.add_parser("verify", help="Check every configured board still returns postings.")

    radar_notify = radar_sub.add_parser("notify", help="Print a short digest of the day's record.")
    radar_notify.add_argument("--date", dest="subcommand_date")
    radar_notify.add_argument("--url", default="", help="Link to the day's record.")

    radar_promote = radar_sub.add_parser("promote", help="Create a Companies/ file from a candidate.")
    radar_promote.add_argument("--key", help="Posting key, e.g. greenhouse:Acme:1")
    radar_promote.add_argument("--company", help="Company or role text; resolved against the store.")
    radar_promote.add_argument("--date", dest="subcommand_date")

    radar_dismiss = radar_sub.add_parser("dismiss", help="Drop a candidate without creating a file.")
    radar_dismiss.add_argument("--key")
    radar_dismiss.add_argument("--company")
    radar_dismiss.add_argument("--date", dest="subcommand_date")

    radar_process = radar_sub.add_parser(
        "process", help="Act on ticked Promote/Dismiss boxes in the day records.")
    radar_process.add_argument("--date", dest="subcommand_date")
    radar_process.add_argument("--write", action="store_true", help="Apply (otherwise dry-run).")

    fork_parser = subparsers.add_parser(
        "resume-fork", help="Fork a baseline resume into a tailored Google Doc.")
    fork_parser.add_argument("--spec", type=Path, required=True, help="Path to the JSON fork spec.")
    fork_parser.add_argument("--folder-id", default=None, help="Drive folder for the copy.")
    fork_group = fork_parser.add_mutually_exclusive_group(required=True)
    fork_group.add_argument("--dry-run", action="store_true", help="Validate only; create nothing.")
    fork_group.add_argument("--write", action="store_true", help="Create and edit the doc.")

    ats = subparsers.add_parser("ats-scan")
    ats.add_argument("--postings", type=Path, required=True)
    return parser.parse_args(argv)


def _verify_companies(companies: Sequence[CompanyRecord], today_value: date) -> list[Issue]:
    issues: list[Issue] = []
    seen: dict[tuple[str, str], CompanyRecord] = {}
    for company in companies:
        for field_name in ("company", "status", "role"):
            if _is_empty(company.frontmatter.get(field_name, "")):
                issues.append(Issue("error", company.rel_path, f"missing required frontmatter field `{field_name}`"))
        if company.status not in INACTIVE_STATUSES:
            for field_name in ("stage", "size", "priority", "source", "next_action"):
                if _is_empty(company.frontmatter.get(field_name, "")):
                    issues.append(Issue("error", company.rel_path, f"missing required frontmatter field `{field_name}`"))
        if company.status and company.status not in VALID_STATUSES:
            issues.append(Issue("error", company.rel_path, f"invalid status `{company.status}`"))
        if company.priority and company.priority not in VALID_PRIORITIES:
            issues.append(Issue("error", company.rel_path, f"invalid priority `{company.priority}`"))
        due = _parse_date(company.next_action_date)
        if due and due < today_value and company.status not in INACTIVE_STATUSES:
            issues.append(Issue("warning", company.rel_path, f"next_action_date is overdue: {company.next_action_date}"))
        key = (company.company.lower(), company.role.lower())
        if key in seen:
            issues.append(Issue("error", company.rel_path, f"duplicate company-role also found in {seen[key].rel_path}"))
        else:
            seen[key] = company
    return issues


def _verify_pipeline(root: Path, companies: Sequence[CompanyRecord]) -> list[Issue]:
    pipeline = root / PIPELINE_PATH
    if not pipeline.exists():
        return [Issue("error", PIPELINE_PATH, "PIPELINE.md is missing")]
    rows = _pipeline_rows(pipeline.read_text(encoding="utf-8"))
    active = [company for company in companies if company.status not in INACTIVE_STATUSES]
    if len(rows) != len(active):
        return [Issue("error", PIPELINE_PATH, f"PIPELINE row count ({len(rows)}) does not match open company files ({len(active)}); regenerate from frontmatter")]
    return []


def _verify_liveness(companies: Sequence[CompanyRecord]) -> list[Issue]:
    issues: list[Issue] = []
    for company in companies:
        for url in company.jd_urls:
            if not _url_is_live(url):
                issues.append(Issue("warning", company.rel_path, f"URL did not pass liveness check: {url}"))
    return issues


def _pipeline_rows(markdown: str) -> list[str]:
    rows: list[str] = []
    in_table = False
    for line in markdown.splitlines():
        if line.startswith("| Company | Role | Stage |"):
            in_table = True
            continue
        if in_table and line.startswith("|---"):
            continue
        if in_table and line.startswith("|"):
            rows.append(line)
            continue
        if in_table and not line.startswith("|"):
            break
    return rows


def _pipeline_row(company: CompanyRecord) -> str:
    return f"| {_company_link(company)} | {_cell(company.role)} | {_cell(company.stage)} | {_cell(company.size)} | {_cell(company.status)} | {_cell(company.last_contact or '-')} | {_cell(company.next_action or '-')} | {_cell(company.next_action_date or '-')} |"


def _company_link(company: CompanyRecord) -> str:
    encoded = "/".join(quote(part) for part in company.rel_path.parts)
    return f"[{_cell(company.company)}]({encoded})"


def _pipeline_sort_key(company: CompanyRecord) -> tuple[int, int, str, str]:
    priority_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    status_order = {"offer": 0, "interview": 1, "interview_scheduling": 2, "screen": 3, "recruiter": 4, "waiting": 5, "applied": 6, "outreach": 7, "prospect": 8, "paused": 9}
    return (priority_order.get(company.priority, 9), status_order.get(company.status, 9), company.next_action_date or "9999-12-31", company.company.lower())


def _keyword_score(text: str, keywords: Sequence[str]) -> int:
    hits = sum(1 for keyword in keywords if keyword in text)
    return min(10, round((hits / max(1, len(keywords))) * 14))


def _level_score(role: str) -> int:
    if any(word in role for word in ("head", "director", "principal", "staff", "lead", "senior")):
        return 10
    if "manager" in role or "product" in role:
        return 6
    return 3


def _comp_score(text: str) -> int:
    if re.search(r"\$[0-9]{3}", text) or any(term in text for term in ("equity", "bonus")):
        return 9
    if "comp" in text or "salary" in text:
        return 6
    return 4


def _interview_probability_score(company: CompanyRecord) -> int:
    score = {"offer": 9, "interview": 7, "screen": 6, "recruiter": 6, "interview_scheduling": 6, "waiting": 5, "applied": 4, "outreach": 4, "prospect": 2}.get(company.status, 2)
    if any(term in company.text.lower() for term in ("referral", "warm", "inbound", "recruiter")):
        score += 3
    return min(10, score)


def _legitimacy_score(company: CompanyRecord) -> int:
    score = 2 if company.company and company.role else 0
    if company.jd_urls:
        score += 4
    if company.recruiter and not _is_empty(company.recruiter):
        score += 2
    if "conversation log" in company.body.lower() or "contacts" in company.body.lower():
        score += 2
    return min(10, score)


def _urgency_score(company: CompanyRecord) -> int:
    if company.priority == "P0":
        return 10
    if company.priority == "P1":
        return 8
    if company.next_action_date and not _is_empty(company.next_action_date):
        return 6
    return 4


def _normalize_posting_score(score: ScoreResult) -> ScoreResult:
    dimensions = dict(score.dimensions)
    dimensions["interview_probability"] = max(dimensions["interview_probability"], 5)
    dimensions["posting_legitimacy"] = max(dimensions["posting_legitimacy"], 8)
    dimensions["urgency"] = max(dimensions["urgency"], 6)
    dimensions["warm_contact_strength"] = max(dimensions["warm_contact_strength"], 5)
    total = round((sum(dimensions.values()) / len(dimensions)) * 10)
    recommendation = "go" if total >= 55 else "maybe" if total >= 45 else "skip"
    return ScoreResult(total=total, recommendation=recommendation, dimensions=dimensions, rationale=("Posting scan uses neutral defaults for missing process data.",))


def _count_by(companies: Sequence[CompanyRecord], key_fn) -> dict[str, int]:
    counts: dict[str, int] = {}
    for company in companies:
        key = key_fn(company)
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _render_counts(label: str, counts: dict[str, int]) -> list[str]:
    lines = [f"### By {label}", "", "| Value | Count |", "|-------|-------|"]
    for value, count in counts.items():
        lines.append(f"| {_cell(value)} | {count} |")
    return lines


def _read_postings(path: Path) -> list[JobPosting]:
    text = path.read_text(encoding="utf-8")
    postings: list[JobPosting] = []
    for block in [block.strip() for block in re.split(r"\n##+\s+", text) if block.strip()]:
        lines = block.splitlines()
        heading = lines[0].strip("# ").strip()
        body = "\n".join(lines[1:]).strip()
        company, title = _split_heading(heading)
        match = re.search(r"https?://\S+", body)
        postings.append(JobPosting(company=company, title=title, url=match.group(0) if match else "", text=body))
    return postings


def _split_heading(heading: str) -> tuple[str, str]:
    for separator in (" - ", " | ", " — "):
        if separator in heading:
            company, title = heading.split(separator, 1)
            return company.strip(), title.strip()
    return heading, heading


def _find_company(root: Path, query: str) -> CompanyRecord:
    matches = [company for company in load_companies(root) if query.lower() in company.company.lower() or query.lower() in company.role.lower()]
    if not matches:
        raise SystemExit(f"No company matched: {query}")
    if len(matches) > 1:
        raise SystemExit("Multiple companies matched: " + ", ".join(company.company for company in matches))
    return matches[0]


def _write_or_check(destination: Path, content: str, args: argparse.Namespace) -> int:
    current = destination.read_text(encoding="utf-8") if destination.exists() else None
    if getattr(args, "check", False):
        return 0 if current == content else 1
    if getattr(args, "dry_run", False) or not getattr(args, "write", False):
        sys.stdout.write(content)
        return 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(content, encoding="utf-8")
    return 0


def _add_write_flags(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--write", action="store_true")


def _date_is_due(value: str | None, today_value: date) -> bool:
    parsed = _parse_date(value)
    return parsed is not None and parsed <= today_value


def _parse_date(value: str | None) -> date | None:
    if value is None or _is_empty(value):
        return None
    match = re.search(r"\d{4}-\d{2}-\d{2}", value)
    if not match:
        return None
    try:
        return date.fromisoformat(match.group(0))
    except ValueError:
        return None


def _normalize_due(value: str | None) -> str | None:
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else value


def _is_empty(value: str | None) -> bool:
    return value is None or value.strip().lower() in EMPTY_MARKERS


def _cell(value: str) -> str:
    return (value or "-").replace("|", "\\|").replace("\n", " ").strip()


def _url_is_live(url: str) -> bool:
    try:
        with urlopen(Request(url, method="HEAD", headers={"User-Agent": "job-search-os/1.0"}), timeout=8) as response:
            return 200 <= response.status < 400
    except Exception:
        return False


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:90] or "untitled"


if __name__ == "__main__":
    raise SystemExit(main())
