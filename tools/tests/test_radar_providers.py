from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.providers import (
    assert_allowed_host,
    fetch_company,
    parse_ashby,
    parse_greenhouse,
    parse_lever,
    parse_workday,
    strip_html,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "radar"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class GreenhouseTests(unittest.TestCase):
    def test_parses_every_job_with_required_fields(self):
        postings = parse_greenhouse(load("greenhouse_acme.json"), "Acme Robotics")
        self.assertEqual(len(postings), 5)
        for posting in postings:
            self.assertEqual(posting.ats, "greenhouse")
            self.assertEqual(posting.company, "Acme Robotics")
            self.assertTrue(posting.job_id)
            self.assertTrue(posting.title)
            self.assertTrue(posting.url.startswith("https://"))

    def test_description_is_plain_text_not_html(self):
        postings = parse_greenhouse(load("greenhouse_acme.json"), "Acme Robotics")
        joined = " ".join(p.description for p in postings)
        self.assertTrue(joined.strip())
        self.assertNotIn("<p>", joined)
        self.assertNotIn("<div", joined)

    def test_missing_location_becomes_empty_string_not_none(self):
        payload = {"jobs": [{"id": 1, "title": "PM", "absolute_url": "https://x.co/1"}]}
        self.assertEqual(parse_greenhouse(payload, "Acme")[0].location, "")


class AshbyTests(unittest.TestCase):
    def test_parses_every_job_with_required_fields(self):
        postings = parse_ashby(load("ashby_globex.json"), "Globex")
        self.assertEqual(len(postings), 5)
        for posting in postings:
            self.assertEqual(posting.ats, "ashby")
            self.assertTrue(posting.job_id)
            self.assertTrue(posting.title)


class LeverTests(unittest.TestCase):
    def test_parses_list_payload_and_reads_title_from_text_field(self):
        postings = parse_lever(load("lever_initech.json"), "Initech")
        self.assertEqual(len(postings), 5)
        for posting in postings:
            self.assertEqual(posting.ats, "lever")
            self.assertEqual(posting.company, "Initech")
            self.assertTrue(posting.title)


class WorkdayTests(unittest.TestCase):
    def test_parses_postings_and_rebuilds_the_public_url(self):
        postings = parse_workday(
            load("workday_umbrella.json"), "Umbrella",
            "https://umbrella.wd5.myworkdayjobs.com", "careers",
        )
        self.assertEqual(len(postings), 5)
        for posting in postings:
            self.assertEqual(posting.ats, "workday")
            self.assertTrue(posting.title)
            self.assertTrue(
                posting.url.startswith("https://umbrella.wd5.myworkdayjobs.com/en-US/careers/"),
                posting.url,
            )

    def test_job_id_is_populated_even_without_bullet_fields(self):
        payload = {"jobPostings": [
            {"title": "PM", "locationsText": "Remote - US",
             "externalPath": "/job/United-States/Product-Manager_JR0001"}
        ]}
        posting = parse_workday(payload, "Acme", "https://acme.wd5.myworkdayjobs.com", "careers")[0]
        self.assertTrue(posting.job_id)


class WorkdayPaginationTests(unittest.TestCase):
    """Regression: Workday sends total=0 on every page after the first.

    Trusting total per-page stopped pagination at page 2 and silently dropped
    postings — Umbrella returned 40 of 89 before this was fixed.
    """

    def _opener(self, pages):
        calls = []

        class FakeResponse:
            def __init__(self, payload):
                self._payload = json.dumps(payload).encode("utf-8")

            def read(self, *args):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def opener(request, timeout=None):
            offset = json.loads(request.data.decode("utf-8"))["offset"]
            calls.append(offset)
            return FakeResponse(pages[offset])

        return opener, calls

    def test_paginates_past_a_zero_total_on_later_pages(self):
        def page(n, total):
            return {"total": total, "jobPostings": [
                {"title": f"PM {i}", "locationsText": "Remote - US",
                 "externalPath": f"/job/US/PM_{i}"} for i in range(n)
            ]}

        pages = {0: page(20, 89), 20: page(20, 0), 40: page(20, 0),
                 60: page(20, 0), 80: page(9, 0)}
        opener, calls = self._opener(pages)
        result = fetch_company(
            {"ats": "workday", "slug": "umbrella", "name": "Umbrella"}, opener=opener
        )
        self.assertEqual(len(result), 89)
        self.assertEqual(calls, [0, 20, 40, 60, 80])

    def test_stops_on_a_short_page(self):
        pages = {0: {"total": 5, "jobPostings": [
            {"title": "PM", "locationsText": "Remote - US", "externalPath": "/job/US/PM_1"}
        ]}}
        opener, calls = self._opener(pages)
        result = fetch_company({"ats": "workday", "slug": "acme", "name": "Acme"}, opener=opener)
        self.assertEqual(len(result), 1)
        self.assertEqual(calls, [0])


class StripHtmlTests(unittest.TestCase):
    def test_collapses_tags_and_whitespace(self):
        self.assertEqual(strip_html("<p>Hello</p>\n<div>  world </div>"), "Hello world")

    def test_empty_input_is_safe(self):
        self.assertEqual(strip_html(""), "")

    def test_decodes_escaped_markup(self):
        # Regression: Greenhouse double-escapes, so &lt;li&gt; survived a
        # single tag-strip and reached the scorer as literal markup.
        self.assertEqual(
            strip_html("&lt;li&gt;Build&amp;nbsp;things&lt;/li&gt;"), "Build things")

    def test_no_html_survives_a_real_greenhouse_payload(self):
        postings = parse_greenhouse(load("greenhouse_acme.json"), "Acme Robotics")
        joined = " ".join(p.description for p in postings)
        for token in ("&lt;", "&gt;", "&amp;", "&nbsp;", "<li>", "<p>"):
            self.assertNotIn(token, joined, token)


class HostGuardTests(unittest.TestCase):
    def test_allows_known_ats_hosts(self):
        assert_allowed_host("https://boards-api.greenhouse.io/v1/boards/x/jobs")
        assert_allowed_host("https://api.ashbyhq.com/posting-api/job-board/x")
        assert_allowed_host("https://api.lever.co/v0/postings/x")

    def test_allows_any_workday_tenant_subdomain(self):
        assert_allowed_host("https://umbrella.wd5.myworkdayjobs.com/wday/cxs/umbrella/careers/jobs")

    def test_rejects_http(self):
        with self.assertRaises(ValueError):
            assert_allowed_host("http://boards-api.greenhouse.io/v1/boards/x/jobs")

    def test_rejects_unknown_host(self):
        with self.assertRaises(ValueError):
            assert_allowed_host("https://evil.example.com/jobs")

    def test_rejects_lookalike_workday_domain(self):
        with self.assertRaises(ValueError):
            assert_allowed_host("https://evil-myworkdayjobs.com/jobs")


class FetchCompanyTests(unittest.TestCase):
    def test_unknown_ats_returns_empty(self):
        self.assertEqual(fetch_company({"ats": "nope", "slug": "x", "name": "X"}), [])

    def test_network_failure_returns_empty_instead_of_raising(self):
        def boom(*args, **kwargs):
            raise OSError("network down")

        result = fetch_company({"ats": "greenhouse", "slug": "x", "name": "X"}, opener=boom)
        self.assertEqual(result, [])


if __name__ == "__main__":
    unittest.main()
