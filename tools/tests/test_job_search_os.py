from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import job_search_os


COMPANY = """---
company: Acme Robotics
stage: Series B
size: ~250
status: interview
role: Senior Product Manager, AI Platform
priority: P0
source: referral
recruiter: Jordan Lee
last_contact: 2026-02-24
next_action: Prepare for virtual onsite
next_action_date: 2026-03-05
resume_ref: https://docs.example.com/acme-resume
---

# Acme Robotics - Senior Product Manager, AI Platform

## Role Details
**JD:** https://jobs.example.com/acme-ai-platform
**Comp:** $200K-$260K + equity
**Location:** Remote US

Build AI agent workflows, model evaluation, enterprise deployment, customer onboarding, analytics, and product operations.

## Contacts

| Name | Title | Profile | Notes |
|------|-------|---------|-------|
| Jordan Lee | Recruiter | - | Referral path |

## Conversation Log

### 2026-02-24 - Hiring Manager Screen - Sam Okafor

**Follow-ups:**
- [ ] Send case study follow-up - me - 2026-02-26
- [x] Confirm onsite date - me - 2026-02-25

## Resume Notes
Emphasize AI deployment, platform product work, customer adoption, and measurable outcomes.
"""


class PublicJobSearchOSTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "Companies").mkdir()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write_company(self, text: str = COMPANY, name: str = "Acme Robotics.md") -> Path:
        path = self.root / "Companies" / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_load_companies_and_extract_followups(self) -> None:
        self.write_company()

        companies = job_search_os.load_companies(self.root)

        self.assertEqual(1, len(companies))
        self.assertEqual("Acme Robotics", companies[0].company)
        self.assertEqual("Send case study follow-up", companies[0].followups[0].task)
        self.assertEqual("2026-02-26", companies[0].followups[0].due)

    def test_score_uses_ten_dimension_rubric(self) -> None:
        self.write_company()
        company = job_search_os.load_companies(self.root)[0]

        score = job_search_os.score_opportunity(company)

        self.assertEqual(10, len(score.dimensions))
        self.assertGreaterEqual(score.total, 70)
        self.assertEqual("go", score.recommendation)

    def test_check_flags_duplicates_and_pipeline_drift(self) -> None:
        self.write_company()
        self.write_company(name="Acme Robotics Copy.md")
        (self.root / "PIPELINE.md").write_text("# Pipeline\n", encoding="utf-8")

        result = job_search_os.verify_job_search(self.root, today="2026-02-25")

        messages = "\n".join(issue.message for issue in result.issues)
        self.assertIn("duplicate company-role", messages)
        self.assertIn("PIPELINE row count", messages)
        self.assertFalse(result.ok)

    def test_pipeline_report_manifest_and_draft_are_generated_from_sample_data(self) -> None:
        self.write_company()
        companies = job_search_os.load_companies(self.root)
        verification = job_search_os.verify_job_search(self.root, today="2026-02-25")

        pipeline = job_search_os.render_pipeline(companies)
        report = job_search_os.render_report(companies, verification=verification, today="2026-02-25")
        manifest = job_search_os.render_resume_manifest(companies[0])
        draft = job_search_os.render_application_draft(companies[0])

        self.assertIn("[Acme Robotics](Companies/Acme%20Robotics.md)", pipeline)
        self.assertIn("## Today", report)
        self.assertIn("## Funnel Analytics", report)
        self.assertIn("External document remains the resume rendering surface", manifest)
        self.assertIn("Review-only", draft)
        self.assertIn("Do not submit automatically", draft)

    def test_ats_scan_ranks_fictional_postings(self) -> None:
        postings = [
            job_search_os.JobPosting(
                title="Principal Product Manager, AI Platform",
                company="Northwind AI",
                url="https://jobs.example.com/northwind",
                text="AI agents, enterprise deployment, evaluation, customer adoption, remote, $240K",
            ),
            job_search_os.JobPosting(
                title="Junior Content Coordinator",
                company="Example Media",
                url="https://jobs.example.com/media",
                text="Entry-level social calendar ownership.",
            ),
        ]

        ranked = job_search_os.rank_postings(postings)

        self.assertEqual("Northwind AI", ranked[0].posting.company)
        self.assertGreater(ranked[0].score.total, ranked[1].score.total)


if __name__ == "__main__":
    unittest.main()
