"""Tests for the attribution, metadata, and duplicate gates.

The regression classes at the bottom encode bugs that a green unit suite did
not prevent: a role rendered three times under three spellings of one employer,
a confident score for a posting whose company was the literal string
`UNAVAILABLE`, and a rationale crediting the candidate with work they did
somewhere else. Each is written against the rendered output rather than a
function's return value, because that is where all three surfaced.

Every company here is fictional and matches the example set used elsewhere in
this repository.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.briefing import render_day
from radar.config import parse_yaml_subset
from radar.integrity import (
    canonical_url,
    collapse_duplicates,
    load_ledger,
    metadata_defect,
    normalize_company,
    normalize_title,
    omission_flags,
    partition_by_metadata,
    same_company,
    validate_attribution,
)
from radar.models import Candidate, Posting

# The shipped example ledger, so these tests fail if radar.config.yml drifts
# out of sync with the gate that reads it.
LEDGER = load_ledger(
    (parse_yaml_subset((ROOT / "radar.config.yml").read_text(encoding="utf-8"))
     .get("scoring") or {}).get("evidence")
)


def posting(company="Acme Robotics", title="Platform Product Manager", job_id="1",
            location="Remote - US", url="", ats="greenhouse"):
    return Posting(ats=ats, company=company, job_id=job_id, title=title,
                   location=location, url=url or f"https://boards.example/{job_id}")


def candidate(score=70, **kwargs):
    return Candidate(posting=posting(**kwargs), family="product", score=score,
                     resume_baseline="B")


class LedgerTests(unittest.TestCase):
    def test_the_shipped_example_ledger_loads(self):
        self.assertTrue(LEDGER.enabled)
        self.assertIn("Harbor Analytics", LEDGER.employers)
        self.assertIn("ai_ml", LEDGER.claims)

    def test_aliases_resolve_to_one_employer(self):
        for alias in ("harbor", "Harbor Analytics", "HARBOR"):
            self.assertEqual(LEDGER.resolve(alias), "Harbor Analytics", alias)

    def test_a_joined_employer_name_resolves(self):
        self.assertEqual(LEDGER.resolve("Harbor/Harbor Analytics"), "Harbor Analytics")

    def test_a_string_naming_two_employers_stays_unresolved(self):
        self.assertIsNone(LEDGER.resolve("Harbor and Vertex"))

    def test_an_employer_with_no_claims_licenses_nothing(self):
        self.assertEqual(LEDGER.employers["Pinnacle Media"], frozenset())
        self.assertFalse(LEDGER.allows("Pinnacle Media", "ai_ml"))

    def test_an_absent_block_disables_the_gate_rather_than_rejecting_all(self):
        for value in (None, {}, "not a mapping", []):
            self.assertFalse(load_ledger(value).enabled, value)

    def test_a_claim_outside_the_vocabulary_is_dropped(self):
        ledger = load_ledger({
            "claims": [{"name": "ai_ml"}],
            "employers": [{"name": "Globex", "aliases": "globex",
                           "claims": "ai_ml|not_a_real_claim"}],
        })
        self.assertEqual(ledger.employers["Globex"], frozenset({"ai_ml"}))


class AttributionTests(unittest.TestCase):
    def test_a_supported_pair_passes(self):
        self.assertTrue(validate_attribution(
            [{"employer": "Harbor Analytics", "claim": "ai_ml"}],
            ["Harbor Analytics ML work is the strongest signal."], LEDGER))

    def test_an_unsupported_pair_is_rejected(self):
        result = validate_attribution(
            [{"employer": "Pinnacle Media", "claim": "ai_ml"}],
            ["Shipped ML at Pinnacle Media."], LEDGER)
        self.assertFalse(result)
        self.assertIn("unsupported: ai_ml attributed to Pinnacle Media", result.violations)

    def test_an_invented_employer_is_rejected(self):
        self.assertFalse(validate_attribution(
            [{"employer": "Umbrella Corp", "claim": "ai_ml"}], [], LEDGER))

    def test_a_claim_outside_the_vocabulary_is_rejected(self):
        self.assertFalse(validate_attribution(
            [{"employer": "Harbor Analytics", "claim": "quantum_supremacy"}], [], LEDGER))

    def test_naming_an_employer_without_declaring_it_is_rejected(self):
        """The obvious route around the pair check: praise in prose, declare nothing."""
        result = validate_attribution(
            [], ["Deployed ML at Pinnacle Media before joining Harbor Analytics."], LEDGER)
        self.assertFalse(result)
        self.assertTrue(any("Pinnacle Media" in v for v in result.violations),
                        result.violations)

    def test_the_hiring_company_may_be_named_without_declaring_it(self):
        result = validate_attribution(
            [{"employer": "Harbor Analytics", "claim": "ai_ml"}],
            ["Globex would value the Harbor Analytics ML work."], LEDGER,
            subject_company="Globex")
        self.assertTrue(result, result.violations)

    def test_a_malformed_evidence_entry_is_rejected(self):
        self.assertFalse(validate_attribution(["Harbor Analytics"], [], LEDGER))


class OmissionTests(unittest.TestCase):
    def test_a_flat_denial_of_held_evidence_is_flagged(self):
        self.assertEqual(len(omission_flags(
            ["Biggest concern: no documented metrics tie to AI model integration."],
            LEDGER)), 1)

    def test_a_qualified_gap_is_not_flagged(self):
        self.assertEqual(omission_flags(
            ["Biggest concern: lacks explicit 8+ years of platform ownership."],
            LEDGER), ())

    def test_limited_proof_is_not_flagged(self):
        self.assertEqual(omission_flags(
            ["Biggest concern: limited direct proof of scaling platform infrastructure."],
            LEDGER), ())

    def test_a_denial_about_something_the_ledger_lacks_is_not_flagged(self):
        self.assertEqual(
            omission_flags(["No documented public-sector experience."], LEDGER), ())

    def test_the_postings_own_title_is_not_a_claim_about_the_candidate(self):
        """A denial quoting the job's own name is not a denial of your record."""
        rationale = ["However, there is no documented experience managing engineering "
                     "teams, which is a core requirement for a Platform Product Manager."]
        self.assertTrue(omission_flags(rationale, LEDGER))
        self.assertEqual(
            omission_flags(rationale, LEDGER,
                           subject_title="Platform Product Manager, Developer Tools"),
            ())


class MetadataTests(unittest.TestCase):
    def test_a_well_formed_posting_has_no_defect(self):
        self.assertIsNone(metadata_defect(posting()))

    def test_placeholder_companies_are_caught(self):
        for value in ("UNAVAILABLE", "unavailable", "Unknown", "N/A", "",
                      "Confidential", "Company Confidential", "--"):
            self.assertEqual(metadata_defect(posting(company=value)),
                             "company did not resolve", value)

    def test_a_missing_title_is_caught(self):
        self.assertEqual(metadata_defect(posting(title="")), "title did not resolve")

    def test_a_missing_url_is_caught(self):
        p = Posting(ats="greenhouse", company="Globex", job_id="1",
                    title="Product Manager", location="Remote - US", url="")
        self.assertEqual(metadata_defect(p), "no destination url")

    def test_a_real_company_containing_a_placeholder_word_survives(self):
        self.assertIsNone(metadata_defect(posting(company="Unknown Worlds Entertainment")))

    def test_partition_splits_clean_from_quarantined(self):
        clean, held = partition_by_metadata(
            [candidate(company="Globex"), candidate(company="UNAVAILABLE")])
        self.assertEqual(len(clean), 1)
        self.assertEqual(held[0][1], "company did not resolve")


class NormalizationTests(unittest.TestCase):
    def test_punctuation_and_spacing_are_not_identity(self):
        self.assertEqual(normalize_company("G.L.O.B.E.X."), normalize_company("Globex"))

    def test_legal_suffixes_are_dropped(self):
        self.assertEqual(normalize_company("Globex Corporation"), "globex")
        self.assertEqual(normalize_company("Globex Bank, N.A."), "globex")

    def test_a_name_that_is_only_a_suffix_survives(self):
        self.assertEqual(normalize_company("The Company"), "thecompany")

    def test_distinct_employers_stay_distinct(self):
        self.assertFalse(same_company("Globex", "Initech"))
        self.assertFalse(same_company("Acme Robotics", "Umbrella Corp"))

    def test_blank_names_never_match(self):
        self.assertFalse(same_company("", ""))
        self.assertFalse(same_company("Globex", ""))

    def test_a_parenthetical_is_location_noise_not_a_different_role(self):
        self.assertEqual(normalize_title("Director, Product (Denver)"),
                         normalize_title("Director, Product"))

    def test_tracking_parameters_are_stripped(self):
        self.assertEqual(canonical_url("https://x.co/job?utm_source=board&gclid=99"),
                         "https://x.co/job")

    def test_meaningful_parameters_survive(self):
        self.assertEqual(canonical_url("https://x.co/j?id=7"), "https://x.co/j?id=7")


class CollapseTests(unittest.TestCase):
    def test_distinct_roles_are_untouched(self):
        kept, dropped = collapse_duplicates(
            [candidate(title="Director, Product"), candidate(title="Staff PM", job_id="2")])
        self.assertEqual(len(kept), 2)
        self.assertEqual(dropped, [])

    def test_the_same_url_collapses(self):
        kept, dropped = collapse_duplicates([
            candidate(score=80, url="https://x.co/a"),
            candidate(score=70, job_id="2", url="https://x.co/a?utm_source=b")])
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].score, 80)
        self.assertEqual(len(dropped), 1)

    def test_the_best_score_survives_regardless_of_order(self):
        kept, _ = collapse_duplicates([
            candidate(score=60, url="https://x.co/a"),
            candidate(score=90, job_id="2", url="https://x.co/a")])
        self.assertEqual(kept[0].score, 90)

    def test_a_different_title_at_one_employer_is_not_a_duplicate(self):
        kept, _ = collapse_duplicates([
            candidate(company="Globex", title="Product Manager, Platform"),
            candidate(company="Globex Corp", title="Director, Product", job_id="2")])
        self.assertEqual(len(kept), 2)


# ── Regressions ─────────────────────────────────────────────────────


class OneRoleThreeSpellingsRegression(unittest.TestCase):
    """One role, three employer spellings, three job ids, three rows.

    The seen-set keys on ats:company:job_id, so no two of these ever collided
    and every unit-level duplicate test stayed green while the briefing showed
    the same job three times.
    """

    ROLE = "Product Manager - Global Platform"
    REAL = [
        ("Globex Corporation, N.A.", "9001", 75),
        ("G.L.O.B.E.X.", "9002", 72),
        ("Globex", "9003", 71),
    ]

    def candidates(self):
        return [candidate(score=score, company=company, job_id=job_id, title=self.ROLE)
                for company, job_id, score in self.REAL]

    def test_the_three_postings_collapse_to_one(self):
        kept, dropped = collapse_duplicates(self.candidates())
        self.assertEqual(len(kept), 1, [c.posting.company for c in kept])
        self.assertEqual(len(dropped), 2)

    def test_the_highest_scoring_copy_is_kept(self):
        kept, _ = collapse_duplicates(self.candidates())
        self.assertEqual(kept[0].score, 75)

    def test_the_survivor_carries_both_folded_keys(self):
        kept, _ = collapse_duplicates(self.candidates())
        self.assertEqual(len(kept[0].duplicate_keys), 2)

    def test_the_briefing_renders_one_row_not_three(self):
        kept, dropped = collapse_duplicates(self.candidates())
        for duplicate in dropped:
            duplicate.candidate.collapsed_into = duplicate.kept_key
        day = render_day(kept + [d.candidate for d in dropped], today="2026-03-01")
        self.assertEqual(len([l for l in day.splitlines() if l.startswith("| 7")]), 1)
        self.assertIn("duplicate posting(s) folded into this row", day)

    def test_a_collapsed_copy_stays_promotable_by_key(self):
        """A loose company match must not delete a role from the store."""
        from radar.store import STORE_RELATIVE, find_candidate, save_candidates

        kept, dropped = collapse_duplicates(self.candidates())
        for duplicate in dropped:
            duplicate.candidate.collapsed_into = duplicate.kept_key
        run = kept + [d.candidate for d in dropped]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            save_candidates(root / STORE_RELATIVE, run, today="2026-03-01")
            for duplicate in dropped:
                found = find_candidate(root / STORE_RELATIVE,
                                       duplicate.candidate.posting.key)
                self.assertIsNotNone(found)
                self.assertEqual(found.collapsed_into, kept[0].posting.key)


class UnresolvedCompanyRegression(unittest.TestCase):
    """A posting whose employer is the literal string `UNAVAILABLE` scored 67."""

    def held(self):
        c = candidate(score=67, company="UNAVAILABLE", job_id="7100",
                      title="Director, Product Management (Denver)")
        c.quarantine_reason = metadata_defect(c.posting) or ""
        return c

    def test_the_posting_is_quarantined(self):
        self.assertEqual(self.held().quarantine_reason, "company did not resolve")

    def test_it_never_reaches_the_ranked_table(self):
        day = render_day([self.held()], today="2026-03-01")
        self.assertNotIn("| 67 |", day)
        self.assertIn("Held for metadata review", day)
        self.assertIn("company did not resolve", day)

    def test_a_quarantined_role_cannot_be_promoted(self):
        from radar.promote import PromoteError, promote
        from radar.store import STORE_RELATIVE, save_candidates

        held = self.held()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            save_candidates(root / STORE_RELATIVE, [held], today="2026-03-01")
            with self.assertRaises(PromoteError) as caught:
                promote(root, held.posting.key, today="2026-03-01")
        self.assertIn("metadata review", str(caught.exception))


class WrongEmployerAttributionRegression(unittest.TestCase):
    """The scorer credited AI/ML delivery to an employer that cannot support it.

    Both employers named were real and both were in the ledger. The claim was
    fluent, specific, and wrong — which is why the check is a structured pair
    lookup and not a sentence parser.
    """

    RATIONALE = [
        "Strong fit: the candidate has proven experience deploying AI/ML products "
        "at Pinnacle Media and Vertex Systems, with metrics on model adoption.",
    ]

    def test_the_original_claim_is_rejected(self):
        result = validate_attribution(
            [{"employer": "Pinnacle Media", "claim": "ai_ml"},
             {"employer": "Vertex Systems", "claim": "ai_ml"}],
            self.RATIONALE, LEDGER, subject_company="Globex")
        self.assertFalse(result)
        self.assertIn("unsupported: ai_ml attributed to Pinnacle Media", result.violations)
        self.assertIn("unsupported: ai_ml attributed to Vertex Systems", result.violations)

    def test_the_same_claim_survives_once_attributed_correctly(self):
        result = validate_attribution(
            [{"employer": "Harbor Analytics", "claim": "ai_ml"}],
            ["Strongest signal is AI/ML product delivery at Harbor Analytics."],
            LEDGER, subject_company="Globex")
        self.assertTrue(result, result.violations)

    def test_no_employer_licenses_people_leadership(self):
        """A claim in the vocabulary that no employer supports must reject everywhere."""
        for name in LEDGER.employers:
            self.assertNotIn("people_leadership", LEDGER.employers[name], name)


class OmissionIsFlaggedNotRejectedRegression(unittest.TestCase):
    """Denying evidence the ledger holds is advisory, deliberately.

    Whether a flat denial is wrong or is a fair statement about this posting's
    specific bar is a judgment call, and a rule strict enough to catch it also
    fails rationales that name a real gap well.
    """

    RATIONALE = [
        "Biggest concern: limited direct proof of applied AI in user-facing "
        "contexts; no documented metrics tie to AI model integration.",
    ]

    def test_the_denial_is_flagged(self):
        self.assertTrue(omission_flags(self.RATIONALE, LEDGER))

    def test_it_is_not_rejected_outright(self):
        self.assertTrue(validate_attribution([], self.RATIONALE, LEDGER))

    def test_the_flag_reaches_the_briefing(self):
        c = candidate(score=72, company="Contoso Health", title="Manager, Applied AI")
        c.rationale = tuple(self.RATIONALE)
        c.review_flags = omission_flags(self.RATIONALE, LEDGER)
        self.assertIn("Check this rationale against your record",
                      render_day([c], today="2026-03-01"))


if __name__ == "__main__":
    unittest.main()
