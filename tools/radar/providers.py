"""Fetch and parse postings from public, unauthenticated ATS endpoints.

Every endpoint here is public and needs no credentials. Parsing is kept
separate from fetching so tests run against recorded fixtures with no network
access.

Provider logic is ported from ~/coding-projects/career-ops/providers/*.mjs,
including its hostname-allowlist approach to SSRF.
"""

from __future__ import annotations

import html
import json
import re
import urllib.request
from urllib.parse import urlparse

from radar.models import Posting

USER_AGENT = "job-search-radar/1.0 (personal job search)"
TIMEOUT_SECONDS = 30

ALLOWED_HOSTS = {
    "boards-api.greenhouse.io",
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "api.ashbyhq.com",
    "api.lever.co",
}

# Workday gives every tenant its own subdomain, so it needs suffix matching.
ALLOWED_HOST_SUFFIXES = (".myworkdayjobs.com",)

_TAG = re.compile(r"<[^>]+>")


def assert_allowed_host(url: str) -> str:
    """Reject anything that is not HTTPS to a known ATS host."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"radar: URL must use HTTPS: {url}")
    host = parsed.hostname or ""
    if host in ALLOWED_HOSTS:
        return url
    if any(host.endswith(suffix) for suffix in ALLOWED_HOST_SUFFIXES):
        return url
    raise ValueError(f"radar: untrusted host {host!r}: {url}")


def strip_html(value: str) -> str:
    """ATS descriptions arrive as HTML. Scoring wants plain text.

    Greenhouse double-escapes: the JSON carries `&lt;li&gt;` and `&amp;nbsp;`,
    so a single tag-strip leaves the markup behind as entity text. Unescape
    twice, then strip, or the description reaching the scorer is mostly HTML.
    """
    if not value:
        return ""
    text = html.unescape(html.unescape(value))
    text = _TAG.sub(" ", text)
    return " ".join(text.replace("\xa0", " ").split())


# ── Parsers ─────────────────────────────────────────────────────────


def parse_greenhouse(payload: dict, company: str) -> list[Posting]:
    postings = []
    for job in payload.get("jobs", []):
        location = (job.get("location") or {}).get("name") or ""
        postings.append(
            Posting(
                ats="greenhouse",
                company=company,
                job_id=str(job.get("id", "")),
                title=job.get("title", ""),
                location=location,
                url=job.get("absolute_url", ""),
                description=strip_html(job.get("content", "")),
                posted_at=(job.get("updated_at") or "")[:10],
            )
        )
    return postings


def parse_ashby(payload: dict, company: str) -> list[Posting]:
    postings = []
    for job in payload.get("jobs", []):
        postings.append(
            Posting(
                ats="ashby",
                company=company,
                job_id=str(job.get("id") or job.get("jobId") or ""),
                title=job.get("title", ""),
                location=job.get("location") or "",
                url=job.get("jobUrl") or job.get("applyUrl") or "",
                description=strip_html(
                    job.get("descriptionPlain") or job.get("descriptionHtml") or ""
                ),
                posted_at=(job.get("publishedAt") or "")[:10],
            )
        )
    return postings


def parse_lever(payload: list, company: str) -> list[Posting]:
    postings = []
    for job in payload:
        categories = job.get("categories") or {}
        postings.append(
            Posting(
                ats="lever",
                company=company,
                job_id=str(job.get("id", "")),
                title=job.get("text", ""),
                location=categories.get("location") or "",
                url=job.get("hostedUrl") or job.get("applyUrl") or "",
                description=strip_html(
                    job.get("descriptionPlain") or job.get("description") or ""
                ),
                posted_at="",
            )
        )
    return postings


def parse_workday(payload: dict, company: str, base_url: str, site: str) -> list[Posting]:
    """Workday returns externalPath, not a full URL — rebuild the public link."""
    postings = []
    for job in payload.get("jobPostings", []):
        path = job.get("externalPath") or ""
        postings.append(
            Posting(
                ats="workday",
                company=company,
                job_id=str(job.get("bulletFields", [""])[0] or path.rsplit("_", 1)[-1] or path),
                title=job.get("title", ""),
                location=job.get("locationsText") or "",
                url=f"{base_url}/en-US/{site}{path}" if path else "",
                description="",
                posted_at=job.get("postedOn") or "",
            )
        )
    return postings


# ── Fetchers ────────────────────────────────────────────────────────


def _get_json(url: str, opener):
    request = urllib.request.Request(
        assert_allowed_host(url), headers={"User-Agent": USER_AGENT}
    )
    with opener(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


def _post_json(url: str, body: dict, opener):
    request = urllib.request.Request(
        assert_allowed_host(url),
        data=json.dumps(body).encode("utf-8"),
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with opener(request, timeout=TIMEOUT_SECONDS) as response:
        return json.load(response)


def _fetch_greenhouse(entry, opener):
    url = f"https://boards-api.greenhouse.io/v1/boards/{entry['slug']}/jobs?content=true"
    return parse_greenhouse(_get_json(url, opener), entry["name"])


def _fetch_ashby(entry, opener):
    url = f"https://api.ashbyhq.com/posting-api/job-board/{entry['slug']}?includeCompensation=true"
    return parse_ashby(_get_json(url, opener), entry["name"])


def _fetch_lever(entry, opener):
    url = f"https://api.lever.co/v0/postings/{entry['slug']}?mode=json"
    return parse_lever(_get_json(url, opener), entry["name"])


WORKDAY_PAGE_SIZE = 20
WORKDAY_MAX_PAGES = 25


def _fetch_workday(entry, opener):
    """Workday paginates 20 at a time and needs a POST with a JSON body."""
    tenant = entry["slug"]
    pod = entry.get("pod", "wd5")
    site = entry.get("site", "careers")
    base_url = f"https://{tenant}.{pod}.myworkdayjobs.com"
    endpoint = f"{base_url}/wday/cxs/{tenant}/{site}/jobs"

    postings: list[Posting] = []
    offset = 0
    total = None
    for _ in range(WORKDAY_MAX_PAGES):
        payload = _post_json(
            endpoint,
            {"limit": WORKDAY_PAGE_SIZE, "offset": offset, "appliedFacets": {}, "searchText": ""},
            opener,
        )
        page = parse_workday(payload, entry["name"], base_url, site)
        postings.extend(page)
        offset += WORKDAY_PAGE_SIZE

        # Workday reports the real total only on the first page and sends
        # total=0 thereafter. Trusting it per-page stops pagination early and
        # silently loses postings — Yahoo returned 40 of 89 that way.
        if total is None:
            total = int(payload.get("total") or 0)

        if len(page) < WORKDAY_PAGE_SIZE:
            break
        if total and offset >= total:
            break
    return postings


def fetch_workday_description(posting: Posting, opener=urllib.request.urlopen) -> str:
    """Fetch one Workday job's description.

    Workday's list endpoint returns titles and locations only, so a posting
    reaches the scorer with no text unless we ask for the detail separately.
    Called lazily — only for postings that already survived filtering — so
    this costs a handful of requests per run, not one per posting on the board.
    """
    url = posting.url
    if "/en-US/" not in url:
        return ""
    base, _, rest = url.partition("/en-US/")
    site, _, path = rest.partition("/")
    if not path:
        return ""
    tenant = urlparse(base).hostname.split(".")[0]
    detail = f"{base}/wday/cxs/{tenant}/{site}/{path}"
    try:
        payload = _get_json(detail, opener)
    except Exception:
        return ""
    info = payload.get("jobPostingInfo") or {}
    return strip_html(info.get("jobDescription") or "")


DESCRIPTION_FETCHERS = {
    "workday": fetch_workday_description,
}


PROVIDERS = {
    "greenhouse": _fetch_greenhouse,
    "ashby": _fetch_ashby,
    "lever": _fetch_lever,
    "workday": _fetch_workday,
}


def fetch_company(entry: dict, opener=urllib.request.urlopen) -> list[Posting]:
    """Fetch one company's board.

    Returns [] and never raises on network failure — a single dead board must
    not take down the whole daily run. Callers surface the count instead.
    """
    fetcher = PROVIDERS.get(entry.get("ats", ""))
    if fetcher is None:
        return []
    try:
        return fetcher(entry, opener)
    except Exception:
        return []
