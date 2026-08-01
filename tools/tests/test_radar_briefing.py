from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.briefing import render_day, render_telegram
from radar.models import Candidate, Posting


def candidate(score, title="Forward Deployed Product Manager", company="Acme Robotics",
              location="United States (Remote)", family="ai_deployment", sponsors=False,
              requires_visa=False):
    posting = Posting(ats="greenhouse", company=company, job_id="1", title=title,
                      location=location, url="https://x.co/1")
    return Candidate(posting=posting, family=family, score=score,
                     dimensions={"location_fit": 10, "level_fit": 10},
                     rationale=("Strong AI deployment match.",),
                     sponsors=sponsors, requires_visa=requires_visa,
                     resume_baseline="A" if family == "ai_deployment" else "B")


class BriefingTests(unittest.TestCase):
    def test_empty_run_says_so_instead_of_rendering_an_empty_table(self):
        output = render_day([], today="2026-07-29")
        self.assertIn("No new roles", output)
        self.assertNotIn("|-------|", output)

    def test_high_scoring_role_gets_a_full_block(self):
        output = render_day([candidate(78)], today="2026-07-29")
        self.assertIn("Acme Robotics", output)
        self.assertIn("Forward Deployed Product Manager", output)
        self.assertIn("United States (Remote)", output)
        self.assertIn("Version A", output)
        self.assertIn("- [ ] Promote", output)
        self.assertIn("Strong AI deployment match.", output)
        self.assertIn("greenhouse:Acme Robotics:1", output)

    def test_low_scoring_role_is_collapsed_into_also_seen(self):
        output = render_day([candidate(30, title="Product Manager")], today="2026-07-29")
        self.assertIn("Also seen", output)
        self.assertNotIn("- [ ] Promote", output)

    def test_unsponsored_international_role_gets_the_visa_warning(self):
        output = render_day([candidate(70, location="Singapore", requires_visa=True)], today="2026-07-29")
        self.assertIn("🛂", output)
        self.assertIn("work authorization", output.lower())

    def test_sponsored_international_role_gets_a_positive_callout_not_a_warning(self):
        output = render_day(
            [candidate(70, location="Sydney, Australia", sponsors=True, requires_visa=True)], today="2026-07-29")
        self.assertIn("visa sponsorship or relocation support", output)
        self.assertNotIn("Confirm work authorization", output)

    def test_us_role_has_no_visa_flag(self):
        output = render_day([candidate(70, location="Chicago, IL")], today="2026-07-29")
        self.assertNotIn("🛂", output)
        self.assertNotIn("work authorization", output.lower())

    def test_product_family_routes_to_version_b(self):
        output = render_day(
            [candidate(70, title="Principal Product Manager", family="product")],
            today="2026-07-29")
        self.assertIn("Version B", output)

    def test_table_row_links_down_to_the_role_block(self):
        # Checkboxes cannot render inside table cells in Obsidian or GitHub, so
        # the table links to the block where the real checkbox lives.
        output = render_day([candidate(78)], today="2026-07-29")
        self.assertIn("[[#Acme Robotics — Forward Deployed Product Manager", output)
        self.assertIn("### Acme Robotics — Forward Deployed Product Manager", output)

    def test_role_block_carries_promote_and_dismiss_checkboxes(self):
        output = render_day([candidate(78)], today="2026-07-29")
        self.assertIn("- [ ] Promote `greenhouse:Acme Robotics:1`", output)
        self.assertIn("- [ ] Dismiss `greenhouse:Acme Robotics:1`", output)

    def test_checkbox_keys_are_parseable_by_the_decisions_module(self):
        import re as _re
        from radar.decisions import _TICKED
        output = render_day([candidate(78)], today="2026-07-29").replace("- [ ] Promote", "- [x] Promote")
        ticked = [ln for ln in output.splitlines() if _TICKED.match(ln)]
        self.assertEqual(len(ticked), 1)
        self.assertEqual(_TICKED.match(ticked[0]).group("key"), "greenhouse:Acme Robotics:1")

    def test_deterministic_only_role_is_labelled_as_such(self):
        output = render_day([candidate(70)], today="2026-07-29")
        self.assertIn("Keyword-scored only", output)

    def test_model_scored_role_names_the_model(self):
        c = candidate(70)
        c.scored_by = "nvidia/nemotron-3-super-120b-a12b:free"
        output = render_day([c], today="2026-07-29")
        self.assertIn("nemotron-3-super", output)
        self.assertNotIn("Keyword-scored only", output)

    def test_ranked_and_also_seen_both_render_in_one_run(self):
        output = render_day([candidate(80), candidate(20, company="Other")],
                                 today="2026-07-29")
        self.assertIn("1 to review", output)
        self.assertIn("Also seen (1", output)


class TelegramTests(unittest.TestCase):
    def test_empty_run_is_a_one_liner(self):
        self.assertEqual(render_telegram([], today="2026-07-29"),
                         "Radar 2026-07-29: no new roles today.")

    def test_low_scoring_only_run_reads_as_empty(self):
        self.assertIn("no new roles", render_telegram([candidate(20)], today="2026-07-29"))

    def test_lists_the_top_three_and_counts_the_rest(self):
        candidates = [candidate(90 - i, company=f"Co{i}") for i in range(5)]
        output = render_telegram(candidates, today="2026-07-29")
        self.assertIn("5 new role(s)", output)
        self.assertIn("Co0", output)
        self.assertIn("Co2", output)
        self.assertNotIn("Co3", output)
        self.assertIn("and 2 more", output)

    def test_includes_the_briefing_link_when_given(self):
        output = render_telegram([candidate(80)], today="2026-07-29",
                                 day_url="https://github.com/x/y")
        self.assertIn("https://github.com/x/y", output)

    def test_stays_short_enough_for_a_push_notification(self):
        candidates = [candidate(90 - i, company=f"Company{i}") for i in range(20)]
        self.assertLess(len(render_telegram(candidates, today="2026-07-29")), 500)


if __name__ == "__main__":
    unittest.main()
