from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.models import Candidate, Posting


class PostingTests(unittest.TestCase):
    def test_key_is_stable_and_namespaced_by_ats(self):
        posting = Posting(
            ats="greenhouse", company="Acme Robotics", job_id="4012345",
            title="Head of ANZ, Applied AI", location="Sydney, Australia",
            url="https://job-boards.greenhouse.io/acme/jobs/4012345",
            description="", posted_at="2026-07-20",
        )
        self.assertEqual(posting.key, "greenhouse:Acme Robotics:4012345")

    def test_key_differs_across_ats_for_the_same_job_id(self):
        common = dict(company="Acme Robotics", job_id="99", title="AI Deployment Manager",
                      location="Australia (Remote)", url="https://example.com/99")
        self.assertNotEqual(
            Posting(ats="greenhouse", **common).key,
            Posting(ats="ashby", **common).key,
        )

    def test_postings_are_hashable_so_they_can_go_in_a_set(self):
        p = Posting(ats="ashby", company="Globex", job_id="1", title="PM",
                    location="SF", url="https://x.co/1")
        self.assertEqual(len({p, p}), 1)


class CandidateTests(unittest.TestCase):
    def test_candidate_defaults_to_unscored(self):
        posting = Posting(ats="ashby", company="Globex", job_id="1",
                          title="AI Deployment Manager", location="San Francisco",
                          url="https://example.com/1")
        candidate = Candidate(posting=posting, family="ai_deployment")
        self.assertIsNone(candidate.score)
        self.assertEqual(candidate.dimensions, {})
        self.assertEqual(candidate.rationale, ())
        self.assertFalse(candidate.sponsors)
        self.assertEqual(candidate.scored_by, "deterministic")

    def test_dimensions_default_is_not_shared_between_instances(self):
        posting = Posting(ats="ashby", company="Globex", job_id="1", title="PM",
                          location="SF", url="https://x.co/1")
        first = Candidate(posting=posting, family="product")
        second = Candidate(posting=posting, family="product")
        first.dimensions["level_fit"] = 10
        self.assertEqual(second.dimensions, {})


if __name__ == "__main__":
    unittest.main()
