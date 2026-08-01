from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.config import RadarConfig, RoleFamily
from radar.filters import Filters, sponsorship_signal
from radar.models import Posting


def config(**overrides) -> RadarConfig:
    base = dict(
        work_authorization=["United States"],
        remote_scope=["US", "U.S.", "USA", "United States"],
        home_metro=["Los Angeles", "Santa Monica"],
        relocation_metros=["Chicago", "Atlanta"],
        international=["Canada", "Vancouver", "Australia", "Sydney", "Melbourne", "Singapore"],
        families=[
            RoleFamily(
                name="ai_deployment", resume_baseline="A",
                titles=["forward deployed", "ai deployment", "applied ai", "deployment manager"],
                guarded_titles=["solutions architect", "transformation lead", "enablement lead"],
                requires_context=["ai", "genai", "agent"],
            ),
            RoleFamily(
                name="product", resume_baseline="B",
                titles=["principal product manager", "staff product manager",
                        "senior product manager", "head of product", "product manager"],
            ),
        ],
        exclude_titles=["intern", "new grad", "associate product manager"],
        companies=[{"name": "Acme", "ats": "greenhouse", "slug": "acme"}],
        models=[], context_files=[], limit=40, time_budget=900.0,
    )
    base.update(overrides)
    return RadarConfig(**base)


def filters(**overrides) -> Filters:
    return Filters(config(**overrides))


def posting(title, location=""):
    return Posting(ats="greenhouse", company="Acme", job_id="1", title=title,
                   location=location, url="https://example.com/1")


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.f = filters()

    def test_specialist_titles_match_the_first_family(self):
        for title in ("Forward Deployed Product Manager",
                      "AI Deployment Manager",
                      "Senior Forward Deployed Engineer",
                      "Head of Applied AI"):
            self.assertEqual(self.f.classify(posting(title)), "ai_deployment", title)

    def test_product_titles_match_the_second_family(self):
        for title in ("Principal Product Manager",
                      "Staff Product Manager, Growth",
                      "Head of Product",
                      "Senior Product Manager, Games"):
            self.assertEqual(self.f.classify(posting(title)), "product", title)

    def test_guarded_titles_need_context_in_the_title(self):
        self.assertEqual(self.f.classify(posting("AI Transformation Lead")), "ai_deployment")
        self.assertEqual(self.f.classify(posting("Applied AI Solutions Architect")), "ai_deployment")

    def test_guarded_titles_without_context_are_rejected(self):
        # Without the guard these match every generic change-management role.
        for title in ("Delivery Solutions Architect",
                      "Transformation Lead",
                      "Enablement Lead",
                      "GTM Enablement Lead"):
            self.assertIsNone(self.f.classify(posting(title)), title)

    def test_excluded_titles_are_rejected_even_when_they_match_a_family(self):
        for title in ("Product Manager Intern",
                      "Associate Product Manager",
                      "Product Manager, New Grad"):
            self.assertIsNone(self.f.classify(posting(title)), title)

    def test_families_are_checked_in_config_order(self):
        # "Forward Deployed Product Manager" matches both families; the first wins.
        self.assertEqual(self.f.classify(posting("Forward Deployed Product Manager")),
                         "ai_deployment")

    def test_an_unrelated_title_matches_nothing(self):
        self.assertIsNone(self.f.classify(posting("Backend Engineer")))


class LocationTierTests(unittest.TestCase):
    def setUp(self):
        self.f = filters()

    def test_workable_remote_scores_highest(self):
        for location in ("Remote - US", "United States (Remote)", "US Remote",
                         "Remote, United States", "Fully Remote"):
            self.assertEqual(self.f.location_tier(location), 10, location)

    def test_home_metro_ranks_below_remote(self):
        # Remote-first by default: an on-site home role sits under remote.
        self.assertEqual(self.f.location_tier("Los Angeles, CA"), 8)
        self.assertLess(self.f.location_tier("Los Angeles, CA"),
                        self.f.location_tier("Remote - US"))

    def test_relocation_metros(self):
        for location in ("Chicago, IL", "Atlanta, GA"):
            self.assertEqual(self.f.location_tier(location), 6, location)

    def test_country_scoped_remote_is_not_workable_remote(self):
        # "Australia (Remote)" means remote *within* Australia and still needs
        # local work rights, so it must not score as remote.
        for location in ("Australia (Remote)", "Canada (Remote)", "Remote - Canada"):
            self.assertEqual(self.f.location_tier(location), 4, location)

    def test_international_on_site_scores_lowest_of_the_targets(self):
        for location in ("Sydney, Australia", "Melbourne, Australia",
                         "Singapore", "Vancouver, BC"):
            self.assertEqual(self.f.location_tier(location), 3, location)

    def test_locations_outside_the_config_are_rejected(self):
        for location in ("London, UK", "Remote - India", "Tokyo, Japan", ""):
            self.assertEqual(self.f.location_tier(location), 0, location)

    def test_multi_location_takes_the_best_tier(self):
        self.assertEqual(self.f.location_tier("London, UK; Remote - US"), 10)

    def test_the_full_ordering(self):
        self.assertEqual(
            [self.f.location_tier(x) for x in
             ("Remote - US", "Los Angeles, CA", "Chicago, IL",
              "Australia (Remote)", "Sydney, Australia", "London, UK")],
            [10, 8, 6, 4, 3, 0])

    def test_config_drives_the_tiers(self):
        # A different search: home is Berlin, no international appetite.
        other = filters(home_metro=["Berlin"], relocation_metros=[], international=[])
        self.assertEqual(other.location_tier("Berlin, Germany"), 8)
        self.assertEqual(other.location_tier("Los Angeles, CA"), 0)
        self.assertEqual(other.location_tier("Sydney, Australia"), 0)


class VisaTests(unittest.TestCase):
    def test_flag_fires_only_outside_work_authorization(self):
        f = filters()
        self.assertTrue(f.requires_visa("Singapore"))
        self.assertTrue(f.requires_visa("Australia (Remote)"))
        self.assertFalse(f.requires_visa("Chicago, IL"))
        self.assertFalse(f.requires_visa("Remote - US"))


class SponsorshipTests(unittest.TestCase):
    def test_detects_an_offer(self):
        for text in ("We offer visa sponsorship for this role.",
                     "Relocation assistance is provided.",
                     "We sponsor work visas for exceptional candidates."):
            self.assertIs(sponsorship_signal(text), True, text)

    def test_detects_a_refusal(self):
        for text in ("We are unable to sponsor visas at this time.",
                     "No visa sponsorship is available.",
                     "Candidates must already have work authorization in Australia."):
            self.assertIs(sponsorship_signal(text), False, text)

    def test_silence_returns_none(self):
        self.assertIsNone(sponsorship_signal("Build great products with a great team."))
        self.assertIsNone(sponsorship_signal(""))

    def test_an_executive_sponsor_is_not_a_visa_offer(self):
        # "sponsor" in a posting far more often means an executive sponsor.
        text = "You will build executive sponsor relationships across the partner org."
        self.assertIsNone(sponsorship_signal(text))

    def test_refusal_beats_an_offer_in_the_same_posting(self):
        text = "Relocation assistance is provided. We cannot sponsor employment visas."
        self.assertIs(sponsorship_signal(text), False)


class LocationFitTests(unittest.TestCase):
    def setUp(self):
        self.f = filters()

    def test_sponsorship_lifts_an_international_role(self):
        base, base_flag = self.f.location_fit("Sydney, Australia", "Great team.")
        lifted, lifted_flag = self.f.location_fit("Sydney, Australia", "Visa sponsorship available.")
        self.assertEqual((base, base_flag), (3, False))
        self.assertEqual((lifted, lifted_flag), (6, True))

    def test_bonus_does_not_apply_where_you_can_already_work(self):
        self.assertEqual(self.f.location_fit("Remote - US", "Relocation assistance provided."),
                         (10, False))

    def test_a_sponsored_international_role_still_ranks_below_workable_remote(self):
        sponsored, _ = self.f.location_fit("Sydney, Australia", "Visa sponsorship available.")
        self.assertLess(sponsored, self.f.location_tier("Remote - US"))


if __name__ == "__main__":
    unittest.main()
