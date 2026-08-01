#!/usr/bin/env python3
"""Fork a baseline resume into a tailored Google Doc via the Docs API.

Replaces the browser-driven Find & Replace workflow. Same operation — the Docs
UI Find & Replace is `replaceAllText` underneath — but scripted, atomic, and
verified.

Why this is formatting-safe
---------------------------
Resumes/README.md warns against building resumes from HTML/markdown, because that
*converts* and discards the 0.5" margins, Calibri, right-aligned tab-stop
dates, and justified bullets. This is a different operation: we copy the
baseline (which inherits every style) and then swap characters inside existing
text runs. Inserted text takes the style of the run it lands in.

The one caveat, same as the UI: if a match spans runs with different styles,
the result collapses to the first run's style. Keep each find-string inside a
single uniform run — a bullet body, a summary sentence — and it never bites.

Why this is safer than the UI
-----------------------------
`replaceAllText` returns `occurrencesChanged`. A failure that corrupted a
skills line in an early version was a silent no-op: the UI's Replace all fired with
no active match and reported nothing. Here a miss returns 0 and we abort.

Usage
-----
    python3 tools/resume_fork.py --spec spec.json --dry-run
    python3 tools/resume_fork.py --spec spec.json --write

Spec format (JSON)::

    {
      "baseline": "B",
      "company": "Affirm",
      "role": "Group PM Agent Enablement",
      "month": "July 2026",
      "replacements": [
        {"find": "exact text in the baseline", "replace": "tailored text"}
      ]
    }

Auth
----
Needs `~/.config/job-search-os/client_secret.json` (OAuth Desktop app) once; the
refresh token caches at `~/.config/job-search-os/gdocs-token.json`. Deliberately
outside the repository so credentials are never committed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

RESUMES_MD = Path("Resumes/README.md")
CONFIG_DIR = Path.home() / ".config" / "job-search-os"
CLIENT_SECRET = CONFIG_DIR / "client_secret.json"
TOKEN_PATH = CONFIG_DIR / "gdocs-token.json"

# documents: write text. drive: copy the baseline — drive.file only covers
# files this app itself created, which the baselines are not.
SCOPES = (
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive",
)

_DOC_ID = re.compile(r"docs\.google\.com/document/d/([A-Za-z0-9_-]+)")
_BASELINE_HEADING = re.compile(r"^###\s+(?P<letter>[AB])\.\s", re.M)
# Bounded so a missing baseline link cannot fall through to the variants list.
_ACTIVE_VERSIONS = re.compile(r"^##\s+Active Versions\s*$(?P<body>.*?)(?=^##\s+\S|\Z)", re.M | re.S)


class ForkError(Exception):
    """Raised when a fork cannot proceed. Message is user-facing."""


@dataclass
class Replacement:
    find: str
    replace: str
    occurrences: int | None = None


@dataclass
class ForkSpec:
    baseline: str
    company: str
    role: str
    month: str
    replacements: list[Replacement] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"Resume — {self.company} — {self.role} — {self.month}"


@dataclass
class ForkResult:
    doc_id: str
    title: str
    url: str
    baseline: str
    replacements: list[Replacement]
    pages: int | None = None


# ── Spec ────────────────────────────────────────────────────────────


def load_spec(path: Path) -> ForkSpec:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_spec(payload)


def parse_spec(payload: dict) -> ForkSpec:
    for key in ("baseline", "company", "role", "month", "replacements"):
        if key not in payload:
            raise ForkError(f"spec is missing required key {key!r}")
    if payload["baseline"] not in {"A", "B"}:
        raise ForkError(f"baseline must be 'A' or 'B', got {payload['baseline']!r}")

    replacements = []
    seen = set()
    for index, item in enumerate(payload["replacements"]):
        find = item.get("find")
        if not find or "replace" not in item:
            raise ForkError(f"replacement {index} needs a non-empty 'find' and a 'replace'")
        if find in seen:
            raise ForkError(f"replacement {index} repeats an earlier 'find': {find[:60]!r}")
        seen.add(find)
        replacements.append(Replacement(find=find, replace=item["replace"]))
    if not replacements:
        raise ForkError("spec has no replacements; nothing to tailor")

    return ForkSpec(
        baseline=payload["baseline"],
        company=payload["company"],
        role=payload["role"],
        month=payload["month"],
        replacements=replacements,
    )


def baseline_doc_ids(repo_root: Path) -> dict[str, str]:
    """Read the Version A/B doc ids out of RESUMES.md.

    Resumes/README.md is the source of truth for these. The ids have changed before,
    and a copy cached in code would drift silently.
    """
    full = (Path(repo_root) / RESUMES_MD).read_text(encoding="utf-8")

    # Scope the search to the Active Versions section. Without this bound, a
    # baseline whose doc link is missing silently picks up the first link in
    # Per-Role Tailored Variants — forking from a variant instead of a
    # baseline, which no later check would catch.
    section = _ACTIVE_VERSIONS.search(full)
    if not section:
        raise ForkError("RESUMES.md has no '## Active Versions' section")
    text = section.group("body")

    headings = list(_BASELINE_HEADING.finditer(text))
    if not headings:
        raise ForkError("no '### A.' / '### B.' baseline heading under Active Versions")

    ids: dict[str, str] = {}
    for index, match in enumerate(headings):
        start = match.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        found = _DOC_ID.search(text, start, end)
        if found and match.group("letter") not in ids:
            ids[match.group("letter")] = found.group(1)

    missing = {"A", "B"} - set(ids)
    if missing:
        raise ForkError(f"RESUMES.md has no doc link under baseline: {', '.join(sorted(missing))}")
    return ids


# ── Document inspection ─────────────────────────────────────────────


def document_text(document: dict) -> str:
    """Flatten a Docs `documents.get` payload to plain text.

    Walks tables and nested elements so a find-string inside a table still
    counts. Used to validate every find-string before any mutation.
    """
    chunks: list[str] = []

    def walk(elements):
        for element in elements or []:
            if "paragraph" in element:
                for run in element["paragraph"].get("elements", []):
                    text_run = run.get("textRun")
                    if text_run:
                        chunks.append(text_run.get("content", ""))
            elif "table" in element:
                for row in element["table"].get("tableRows", []):
                    for cell in row.get("tableCells", []):
                        walk(cell.get("content"))
            elif "tableOfContents" in element:
                walk(element["tableOfContents"].get("content"))

    walk(document.get("body", {}).get("content"))
    for tab in document.get("tabs", []) or []:
        walk(tab.get("documentTab", {}).get("body", {}).get("content"))
    return "".join(chunks)


def check_find_strings(text: str, replacements) -> list[str]:
    """Return a problem per find-string that is absent or ambiguous.

    Run against the baseline *before* copying anything. Catching a typo here
    costs nothing; catching it after the copy leaves a junk doc in Drive.
    """
    problems = []
    for replacement in replacements:
        count = text.count(replacement.find)
        if count == 0:
            problems.append(f"not found in baseline: {replacement.find[:70]!r}")
        elif count > 1:
            problems.append(
                f"matches {count} times, expected exactly 1: {replacement.find[:70]!r}"
            )
    return problems


def count_pdf_pages(pdf_bytes: bytes) -> int | None:
    """Count pages in an exported PDF.

    Page count is a rendering property and is not exposed by the Docs API, so a
    one-page check means exporting. Returns None when the structure is not
    recognizable rather than guessing.
    """
    if not pdf_bytes.startswith(b"%PDF"):
        return None
    # /Type /Page but not /Type /Pages
    pages = len(re.findall(rb"/Type\s*/Page(?![s])", pdf_bytes))
    return pages or None


# ── Fork ────────────────────────────────────────────────────────────


def build_requests(replacements) -> list[dict]:
    return [
        {
            "replaceAllText": {
                "containsText": {"text": r.find, "matchCase": True},
                "replaceText": r.replace,
            }
        }
        for r in replacements
    ]


def fork_resume(
    spec: ForkSpec,
    *,
    repo_root: Path,
    docs,
    drive,
    dry_run: bool = True,
    folder_id: str | None = None,
    verify_pages: bool = True,
) -> ForkResult:
    """Copy the baseline and apply the spec's replacements.

    Validates every find-string against the baseline first, so a dry run gives
    the same confidence as a write without creating anything.
    """
    baseline_id = baseline_doc_ids(repo_root)[spec.baseline]

    baseline_doc = docs.documents().get(documentId=baseline_id).execute()
    problems = check_find_strings(document_text(baseline_doc), spec.replacements)
    if problems:
        raise ForkError(
            "baseline validation failed; nothing was created:\n  - " + "\n  - ".join(problems)
        )

    if dry_run:
        return ForkResult(
            doc_id="",
            title=spec.title,
            url="",
            baseline=spec.baseline,
            replacements=spec.replacements,
        )

    # Drive v3 names files with `name`. `title` is the v2 field and is silently
    # ignored — a live run on 2026-07-29 produced "Copy of 2026 Resume PM
    # Version" with no error, so the returned name is asserted below.
    body = {"name": spec.title}
    if folder_id:
        body["parents"] = [folder_id]
    copy = drive.files().copy(fileId=baseline_id, body=body, fields="id,name").execute()
    doc_id = copy["id"]

    actual_name = copy.get("name")
    if actual_name and actual_name != spec.title:
        raise ForkError(
            f"doc {doc_id} was created but named {actual_name!r} instead of {spec.title!r}. "
            "Rename it by hand or delete it and retry."
        )

    response = (
        docs.documents()
        .batchUpdate(documentId=doc_id, body={"requests": build_requests(spec.replacements)})
        .execute()
    )

    # This is the check the browser workflow could not make.
    replies = response.get("replies") or []
    misses = []
    for replacement, reply in zip(spec.replacements, replies):
        changed = (reply or {}).get("replaceAllText", {}).get("occurrencesChanged", 0)
        replacement.occurrences = changed
        if changed != 1:
            misses.append(f"{changed} occurrence(s) changed for {replacement.find[:60]!r}")
    if len(replies) != len(spec.replacements):
        misses.append(
            f"got {len(replies)} replies for {len(spec.replacements)} replacements"
        )
    if misses:
        raise ForkError(
            f"doc {doc_id} was created but replacements did not apply cleanly:\n  - "
            + "\n  - ".join(misses)
            + "\nInspect or delete it before retrying."
        )

    pages = None
    if verify_pages:
        try:
            pdf = drive.files().export(fileId=doc_id, mimeType="application/pdf").execute()
            pages = count_pdf_pages(pdf if isinstance(pdf, bytes) else bytes(pdf))
        except Exception:
            pages = None  # best effort; never fail a good fork on the page check

    return ForkResult(
        doc_id=doc_id,
        title=spec.title,
        url=f"https://docs.google.com/document/d/{doc_id}/edit",
        baseline=spec.baseline,
        replacements=spec.replacements,
        pages=pages,
    )


# ── Auth and CLI ────────────────────────────────────────────────────


def build_services():
    """Build (docs, drive) clients. Imported lazily so tests never need auth."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), list(SCOPES))
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not CLIENT_SECRET.exists():
            raise ForkError(
                f"missing {CLIENT_SECRET}. Create an OAuth client (type: Desktop app) in a "
                "Google Cloud project with the Docs and Drive APIs enabled, download the "
                "JSON, and save it there."
            )
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), list(SCOPES))
        creds = flow.run_local_server(port=0)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
        TOKEN_PATH.chmod(0o600)

    return build("docs", "v1", credentials=creds), build("drive", "v3", credentials=creds)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fork a baseline resume into a tailored Google Doc.")
    parser.add_argument("--spec", type=Path, required=True, help="Path to the JSON fork spec.")
    parser.add_argument("--vault-root", type=Path, default=Path.cwd())
    parser.add_argument("--folder-id", default=None, help="Drive folder for the copy.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Validate only; create nothing.")
    group.add_argument("--write", action="store_true", help="Create and edit the doc.")
    args = parser.parse_args(argv)

    try:
        spec = load_spec(args.spec)
        docs, drive = build_services()
        result = fork_resume(
            spec,
            repo_root=args.repo_root,
            docs=docs,
            drive=drive,
            dry_run=args.dry_run,
            folder_id=args.folder_id,
        )
    except ForkError as error:
        sys.stderr.write(f"ERROR resume_fork: {error}\n")
        return 1

    if args.dry_run:
        sys.stdout.write(
            f"dry run OK — all {len(spec.replacements)} find-strings matched exactly once "
            f"in baseline {spec.baseline}\n  would create: {spec.title}\n"
        )
        return 0

    sys.stdout.write(f"created: {result.title}\n{result.url}\n")
    for replacement in result.replacements:
        sys.stdout.write(f"  ok  ({replacement.occurrences}x) {replacement.find[:60]!r}\n")
    if result.pages is None:
        sys.stdout.write("  page count unavailable — check one page by eye\n")
    elif result.pages == 1:
        sys.stdout.write("  verified one page\n")
    else:
        sys.stdout.write(f"  WARNING: {result.pages} pages — trim before sending\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
