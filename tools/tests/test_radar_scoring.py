from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.models import Candidate, Posting
from radar.scoring import (
    DIMENSION_NAMES,
    MODEL_OWNED_DIMENSIONS,
    build_prompt,
    parse_response,
    score_candidate,
    score_candidates,
)

GOOD = {name: 7 for name in MODEL_OWNED_DIMENSIONS}
GOOD["rationale"] = ["Strong enterprise AI deployment match.", "Level is a slight reach."]


def payload(**overrides):
    body = dict(GOOD)
    body.update(overrides)
    return json.dumps(body)


def candidate(location="Remote - US", score=50, location_fit=10):
    posting = Posting(ats="greenhouse", company="Acme Robotics", job_id="1",
                      title="AI Deployment Manager", location=location,
                      url="https://x.co/1", description="Deploy AI agents for enterprises.")
    dims = {name: 5 for name in DIMENSION_NAMES}
    dims["location_fit"] = location_fit
    return Candidate(posting=posting, family="ai_deployment", score=score,
                     dimensions=dims, resume_baseline="A")


class ParseResponseTests(unittest.TestCase):
    def test_parses_a_bare_object(self):
        parsed = parse_response(payload())
        self.assertEqual(set(parsed.dimensions), set(MODEL_OWNED_DIMENSIONS))
        self.assertEqual(len(parsed.rationale), 2)

    def test_parses_a_fenced_block(self):
        self.assertIsNotNone(parse_response(f"```json\n{payload()}\n```"))

    def test_parses_json_wrapped_in_prose(self):
        text = f"Here is my assessment.\n{payload()}\nLet me know if you need more."
        self.assertIsNotNone(parse_response(text))

    def test_braces_inside_strings_do_not_break_extraction(self):
        text = payload(rationale=["Uses {curly} braces in text.", "Second point."])
        parsed = parse_response(text)
        self.assertIsNotNone(parsed)
        self.assertIn("{curly}", parsed[1][0])

    def test_clamps_out_of_range_values(self):
        parsed = parse_response(payload(level_fit=99, comp_fit=-4))
        self.assertEqual(parsed[0]["level_fit"], 10)
        self.assertEqual(parsed[0]["comp_fit"], 0)

    def test_accepts_floats_and_numeric_strings(self):
        parsed = parse_response(payload(level_fit=7.9, comp_fit="6"))
        self.assertEqual(parsed[0]["level_fit"], 7)
        self.assertEqual(parsed[0]["comp_fit"], 6)

    def test_missing_dimension_is_rejected(self):
        body = dict(GOOD)
        del body["trajectory"]
        self.assertIsNone(parse_response(json.dumps(body)))

    def test_non_numeric_dimension_is_rejected(self):
        self.assertIsNone(parse_response(payload(urgency="very high")))

    def test_truncated_json_is_rejected_not_guessed_at(self):
        # This is the real failure mode: max_tokens cuts the rationale mid-string.
        self.assertIsNone(parse_response(payload()[:120]))

    def test_chain_of_thought_with_no_json_is_rejected(self):
        text = "We need to output JSON with keys and integer scores 0-10. We must evaluate"
        self.assertIsNone(parse_response(text))

    def test_empty_and_garbage_input_is_safe(self):
        for text in ("", "   ", "not json at all", "[]", "null"):
            self.assertIsNone(parse_response(text), text)

    def test_string_rationale_is_normalized_to_a_tuple(self):
        parsed = parse_response(payload(rationale="Only one sentence."))
        self.assertEqual(parsed[1], ("Only one sentence.",))

    def test_missing_rationale_is_tolerated(self):
        body = dict(GOOD)
        del body["rationale"]
        parsed = parse_response(json.dumps(body))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[1], ())

    def test_location_fit_from_the_model_is_ignored(self):
        parsed = parse_response(payload(location_fit=1))
        self.assertNotIn("location_fit", parsed[0])


class BuildPromptTests(unittest.TestCase):
    def test_includes_the_posting_and_context(self):
        prompt = build_prompt(candidate(), context="Jordan Rivera, Principal PM.")
        self.assertIn("Acme Robotics", prompt)
        self.assertIn("AI Deployment Manager", prompt)
        self.assertIn("Jordan Rivera, Principal PM.", prompt)

    def test_empty_description_is_labelled_not_blank(self):
        c = candidate()
        c.posting = Posting(ats="workday", company="Umbrella", job_id="1", title="PM",
                            location="Remote - US", url="https://x.co/1", description="")
        self.assertIn("(no description available)", build_prompt(c, context=""))


class ScoreCandidateTests(unittest.TestCase):
    def test_successful_score_replaces_dimensions_and_records_the_model(self):
        c = candidate()
        ok = score_candidate(c, "ctx", "key", caller=lambda m, p, k: payload())
        self.assertTrue(ok)
        self.assertEqual(c.dimensions["narrative_fit"], 7)
        self.assertEqual(c.scored_by, "nvidia/nemotron-3-super-120b-a12b:free")
        self.assertEqual(len(c.rationale), 2)

    def test_deterministic_location_fit_survives_the_model(self):
        # The model cannot know the candidate's work authorization. Its guess is dropped.
        c = candidate(location="Sydney, Australia", location_fit=3)
        score_candidate(c, "ctx", "key", caller=lambda m, p, k: payload(location_fit=10))
        self.assertEqual(c.dimensions["location_fit"], 3)

    def test_score_is_recomputed_from_the_merged_dimensions(self):
        c = candidate(location_fit=10)
        score_candidate(c, "ctx", "key", caller=lambda m, p, k: payload())
        expected = round((sum(c.dimensions.values()) / len(c.dimensions)) * 10)
        self.assertEqual(c.score, expected)

    def test_chain_advances_past_a_failing_model(self):
        tried = []

        def caller(model, prompt, key):
            tried.append(model)
            if len(tried) == 1:
                raise OSError("429 Too Many Requests")
            return payload()

        c = candidate()
        self.assertTrue(score_candidate(c, "ctx", "key", caller=caller))
        self.assertEqual(len(tried), 2)
        self.assertEqual(c.scored_by, "openai/gpt-oss-20b:free")

    def test_chain_advances_past_an_unparseable_response(self):
        responses = iter(["thinking out loud, no json here", payload()])
        c = candidate()
        self.assertTrue(score_candidate(c, "ctx", "key", caller=lambda m, p, k: next(responses)))
        self.assertEqual(c.scored_by, "openai/gpt-oss-20b:free")

    def test_all_models_failing_leaves_the_deterministic_score_intact(self):
        c = candidate(score=61)
        before = dict(c.dimensions)

        def boom(model, prompt, key):
            raise OSError("down")

        self.assertFalse(score_candidate(c, "ctx", "key", caller=boom))
        self.assertEqual(c.score, 61)
        self.assertEqual(c.dimensions, before)
        self.assertEqual(c.scored_by, "deterministic")
        self.assertEqual(c.rationale, ())


class ScoreCandidatesTests(unittest.TestCase):
    def test_only_the_top_limit_candidates_are_scored(self):
        candidates = [candidate(score=90 - i) for i in range(10)]
        calls = []

        def caller(model, prompt, key):
            calls.append(model)
            return payload()

        score_candidates(candidates, "ctx", "key", limit=3, caller=caller, sleep=lambda s: None)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sum(1 for c in candidates if c.scored_by != "deterministic"), 3)

    def test_unscored_candidates_are_still_returned(self):
        candidates = [candidate(score=90 - i) for i in range(5)]
        result = score_candidates(candidates, "ctx", "key", limit=2,
                                  caller=lambda m, p, k: payload(), sleep=lambda s: None)
        self.assertEqual(len(result), 5)

    def test_results_are_resorted_after_scoring(self):
        candidates = [candidate(score=90 - i) for i in range(5)]
        result = score_candidates(candidates, "ctx", "key", limit=5,
                                  caller=lambda m, p, k: payload(), sleep=lambda s: None)
        scores = [c.score for c in result]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_rate_limit_sleep_happens_between_calls_not_before_the_first(self):
        slept = []
        candidates = [candidate(score=90 - i) for i in range(3)]
        score_candidates(candidates, "ctx", "key", limit=3,
                         caller=lambda m, p, k: payload(), sleep=slept.append)
        self.assertEqual(len(slept), 2)
        self.assertTrue(all(s > 0 for s in slept))

    def test_time_budget_stops_the_pass_early(self):
        # Regression: free models degrade without warning. On 2026-07-28 the
        # primary began returning empty responses, pushing every candidate onto
        # slower fallbacks and stretching a run past 35 minutes.
        candidates = [candidate(score=90 - i) for i in range(20)]
        ticks = iter([0, 0, 5, 10, 999, 999, 999])
        calls = []
        score_candidates(candidates, "ctx", "key", limit=20,
                         caller=lambda m, p, k: calls.append(m) or payload(),
                         sleep=lambda s: None, clock=lambda: next(ticks),
                         time_budget=100)
        self.assertLess(len(calls), 20)
        self.assertGreater(len(calls), 0)

    def test_unscored_candidates_after_the_budget_keep_their_deterministic_score(self):
        candidates = [candidate(score=90 - i) for i in range(5)]
        ticks = iter([0, 999, 999, 999, 999, 999])
        score_candidates(candidates, "ctx", "key", limit=5,
                         caller=lambda m, p, k: payload(), sleep=lambda s: None,
                         clock=lambda: next(ticks), time_budget=100)
        self.assertTrue(all(c.scored_by == "deterministic" for c in candidates))
        self.assertEqual([c.score for c in candidates], [90, 89, 88, 87, 86])

    def test_a_zero_budget_means_unlimited_not_no_scoring(self):
        candidates = [candidate(score=90)]
        calls = []
        score_candidates(candidates, "ctx", "key", limit=1,
                         caller=lambda m, p, k: calls.append(m) or payload(),
                         sleep=lambda s: None, time_budget=0)
        self.assertEqual(len(calls), 1)

    def test_a_limit_of_zero_scores_nothing(self):
        candidates = [candidate()]
        calls = []
        score_candidates(candidates, "ctx", "key", limit=0,
                         caller=lambda m, p, k: calls.append(m) or payload(),
                         sleep=lambda s: None)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
