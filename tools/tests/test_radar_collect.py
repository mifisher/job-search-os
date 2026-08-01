from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import job_search_os
from radar.collect import collect, deterministic_score, enrich_descriptions
from radar.config import RadarConfig, RoleFamily
from radar.filters import Filters
from radar.models import Posting

COMPANY_FILE = """---
company: {company}
stage: Private
size: unknown
status: {status}
role: PM
priority: P1
source: inbound
recruiter: -
last_contact: 2026-03-01
next_action: Follow up
next_action_date: 2026-04-01
resume_ref: https://docs.google.com/document/d/abc/edit
---

# {company} - PM
"""


def config():
    return RadarConfig(
        work_authorization=["United States"],
        remote_scope=["US", "United States"],
        home_metro=["Los Angeles"],
        relocation_metros=["Chicago"],
        international=["Singapore", "Australia"],
        families=[
            RoleFamily(name="ai_deployment", resume_baseline="A",
                       titles=["forward deployed", "ai deployment"]),
            RoleFamily(name="product", resume_baseline="B",
                       titles=["principal product manager", "head of product",
                               "senior product manager", "product manager"]),
        ],
        exclude_titles=["intern"],
        companies=[{"name": "Acme", "ats": "greenhouse", "slug": "acme", "enabled": "true"}],
        models=[], context_files=[], limit=40, time_budget=900.0,
    )


def posting(job_id="1", title="Principal Product Manager", location="Remote - US",
            company="Acme", description=""):
    return Posting(ats="greenhouse", company=company, job_id=job_id, title=title,
                   location=location, url=f"https://example.com/{job_id}",
                   description=description)


class DeterministicScoreTests(unittest.TestCase):
    def setUp(self):
        self.filters = Filters(config())

    def test_emits_every_rubric_dimension(self):
        total, dimensions, _ = deterministic_score(
            posting(description="AI agent platform for enterprise customers"), self.filters)
        self.assertEqual(set(dimensions), set(job_search_os.DIMENSION_NAMES))
        self.assertGreater(total, 0)

    def test_remote_outscores_home_which_outscores_international(self):
        _, remote, _ = deterministic_score(posting(location="Remote - US"), self.filters)
        _, home, _ = deterministic_score(posting(location="Los Angeles, CA"), self.filters)
        _, intl, _ = deterministic_score(posting(location="Singapore"), self.filters)
        self.assertGreater(remote["location_fit"], home["location_fit"])
        self.assertGreater(home["location_fit"], intl["location_fit"])

    def test_sponsorship_in_the_posting_lifts_an_international_role(self):
        _, plain, plain_flag = deterministic_score(
            posting(location="Singapore", description="Build things."), self.filters)
        _, lifted, lifted_flag = deterministic_score(
            posting(location="Singapore", description="Visa sponsorship available."), self.filters)
        self.assertGreater(lifted["location_fit"], plain["location_fit"])
        self.assertFalse(plain_flag)
        self.assertTrue(lifted_flag)


class EnrichDescriptionsTests(unittest.TestCase):
    """Workday's list endpoint returns no description, so it is fetched separately."""

    def _workday(self, description=""):
        return Posting(ats="workday", company="Acme", job_id="1", title="Senior Product Manager",
                       location="Remote - US", url="https://example.com/1",
                       description=description)

    def test_fills_in_a_missing_description(self):
        result = enrich_descriptions([(self._workday(), "product")],
                                     fetchers={"workday": lambda p: "Real posting text."})
        self.assertEqual(result[0][0].description, "Real posting text.")

    def test_does_not_refetch_one_that_already_has_a_description(self):
        calls = []
        enrich_descriptions([(self._workday("already here"), "product")],
                            fetchers={"workday": lambda p: calls.append(p) or "new"})
        self.assertEqual(calls, [])

    def test_a_failed_fetch_leaves_the_posting_usable(self):
        result = enrich_descriptions([(self._workday(), "product")],
                                     fetchers={"workday": lambda p: ""})
        self.assertEqual(result[0][0].description, "")


class CollectTests(unittest.TestCase):
    def _repo(self, tmp):
        root = Path(tmp)
        (root / "Companies").mkdir(parents=True)
        return root

    def test_returns_only_matching_unseen_postings(self):
        postings = [
            posting("1", "Principal Product Manager", "Remote - US"),
            posting("2", "Backend Engineer", "Remote - US"),
            posting("3", "Principal Product Manager", "London, UK"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            found = collect(root, today="2026-03-01", fetcher=lambda e: postings, config=config())
            self.assertEqual([c.posting.job_id for c in found], ["1"])
            self.assertEqual(found[0].family, "product")
            self.assertEqual(found[0].resume_baseline, "B")

    def test_specialist_role_routes_to_its_configured_baseline(self):
        postings = [posting("1", "Forward Deployed Product Manager", "Remote - US")]
        with tempfile.TemporaryDirectory() as tmp:
            found = collect(self._repo(tmp), today="2026-03-01",
                            fetcher=lambda e: postings, config=config())
            self.assertEqual(found[0].resume_baseline, "A")

    def test_visa_flag_is_carried_on_the_candidate(self):
        postings = [posting("1", "Principal Product Manager", "Singapore")]
        with tempfile.TemporaryDirectory() as tmp:
            found = collect(self._repo(tmp), today="2026-03-01",
                            fetcher=lambda e: postings, config=config())
            self.assertTrue(found[0].requires_visa)

    def test_dry_run_does_not_consume_the_roles_it_previews(self):
        postings = [posting("1")]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            preview = collect(root, today="2026-03-01", fetcher=lambda e: postings,
                              record=False, config=config())
            self.assertEqual(len(preview), 1)
            self.assertFalse((root / "data" / "radar-seen.tsv").exists())
            real = collect(root, today="2026-03-01", fetcher=lambda e: postings,
                           record=True, config=config())
            self.assertEqual(len(real), 1)

    def test_second_run_returns_nothing_new(self):
        postings = [posting("1")]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            first = collect(root, today="2026-03-01", fetcher=lambda e: postings, config=config())
            second = collect(root, today="2026-03-02", fetcher=lambda e: postings, config=config())
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])

    def test_company_already_active_in_the_pipeline_is_suppressed(self):
        postings = [posting("1")]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            (root / "Companies" / "Acme.md").write_text(
                COMPANY_FILE.format(company="Acme", status="interview"), encoding="utf-8")
            self.assertEqual(
                collect(root, today="2026-03-01", fetcher=lambda e: postings, config=config()), [])

    def test_a_closed_company_is_not_suppressed(self):
        postings = [posting("1")]
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            (root / "Companies" / "Acme.md").write_text(
                COMPANY_FILE.format(company="Acme", status="rejected"), encoding="utf-8")
            self.assertEqual(
                len(collect(root, today="2026-03-01", fetcher=lambda e: postings, config=config())), 1)

    def test_results_are_sorted_by_score_descending(self):
        postings = [
            posting("1", "Product Manager", "Singapore"),
            posting("2", "Head of Product", "Remote - US",
                    description="AI agent platform, enterprise growth, analytics"),
            posting("3", "Senior Product Manager", "Chicago, IL"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            found = collect(self._repo(tmp), today="2026-03-01",
                            fetcher=lambda e: postings, config=config())
            scores = [c.score for c in found]
            self.assertEqual(scores, sorted(scores, reverse=True))
            self.assertEqual(found[0].posting.job_id, "2")

    def test_a_board_returning_nothing_does_not_break_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                collect(self._repo(tmp), today="2026-03-01", fetcher=lambda e: [], config=config()),
                [])


if __name__ == "__main__":
    unittest.main()
