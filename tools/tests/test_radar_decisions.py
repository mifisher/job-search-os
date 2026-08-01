from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import job_search_os
from radar import decisions as dec
from radar.models import Candidate, Posting
from radar.promote import process_decisions
from radar.store import STORE_RELATIVE, load_candidates, merge_candidates, save_candidates

DAY = """# Job Search Radar — 2026-07-29

## 2 to review

| Score | Company | Role | Location | Resume |
|-------|---------|------|----------|--------|
| 83 | Globex | [[#Globex — Agent Enablement\\|Agent Enablement]] | Remote US | A |

### Globex — Agent Enablement

**JD:** https://x.co/1

- [x] Promote `greenhouse:Globex:1`
- [ ] Dismiss `greenhouse:Globex:1`

### Initech — Senior Product Manager

**JD:** https://x.co/2

- [ ] Promote `ashby:Initech:2`
- [x] Dismiss `ashby:Initech:2`

### Umbrella Corp — AI adoption lead

**JD:** https://x.co/3

- [ ] Promote `ashby:Umbrella Corp:3`
- [ ] Dismiss `ashby:Umbrella Corp:3`
"""


def candidate(company, job_id, ats="greenhouse", title="Agent Enablement", score=80):
    posting = Posting(ats=ats, company=company, job_id=job_id, title=title,
                      location="Remote - US", url=f"https://x.co/{job_id}",
                      description="Deploy AI.", posted_at="2026-07-20")
    return Candidate(posting=posting, family="ai_deployment", score=score,
                     dimensions={n: 7 for n in job_search_os.DIMENSION_NAMES},
                     rationale=("Good fit.",), resume_baseline="A")


class FindDecisionsTests(unittest.TestCase):
    def _radar(self, tmp, body=DAY):
        radar = Path(tmp) / dec.RADAR_RELATIVE
        radar.mkdir(parents=True)
        (radar / "2026-07-29.md").write_text(body, encoding="utf-8")
        return radar

    def test_finds_only_ticked_boxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = dec.find_decisions(self._radar(tmp))
            self.assertEqual(
                sorted((d.action, d.key) for d in found),
                [("dismiss", "ashby:Initech:2"), ("promote", "greenhouse:Globex:1")],
            )

    def test_unticked_role_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys = {d.key for d in dec.find_decisions(self._radar(tmp))}
            self.assertNotIn("ashby:Umbrella Corp:3", keys)

    def test_ignores_non_day_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = self._radar(tmp)
            (radar / "DESIGN.md").write_text("- [x] Promote `greenhouse:Nope:9`\n", encoding="utf-8")
            keys = {d.key for d in dec.find_decisions(radar)}
            self.assertNotIn("greenhouse:Nope:9", keys)

    def test_day_files_are_returned_oldest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = self._radar(tmp)
            (radar / "2026-07-28.md").write_text("x", encoding="utf-8")
            (radar / "2026-07-30.md").write_text("x", encoding="utf-8")
            self.assertEqual([p.name for p in dec.day_files(radar)],
                             ["2026-07-28.md", "2026-07-29.md", "2026-07-30.md"])

    def test_uppercase_x_counts_as_ticked(self):
        with tempfile.TemporaryDirectory() as tmp:
            radar = self._radar(tmp, "- [X] Promote `greenhouse:Globex:1`\n")
            self.assertEqual(len(dec.find_decisions(radar)), 1)

    def test_missing_radar_dir_is_empty_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(dec.find_decisions(Path(tmp) / "absent"), [])


class DedupeTests(unittest.TestCase):
    def test_promote_beats_dismiss_when_both_are_ticked(self):
        both = [
            dec.Decision("dismiss", "k", Path("f"), 1),
            dec.Decision("promote", "k", Path("f"), 2),
        ]
        self.assertEqual([d.action for d in dec.dedupe(both)], ["promote"])
        self.assertEqual([d.action for d in dec.dedupe(list(reversed(both)))], ["promote"])

    def test_distinct_keys_are_all_kept(self):
        self.assertEqual(len(dec.dedupe([
            dec.Decision("promote", "a", Path("f"), 1),
            dec.Decision("dismiss", "b", Path("f"), 2),
        ])), 2)


class ProcessTests(unittest.TestCase):
    def _vault(self, tmp):
        root = Path(tmp)
        (root / dec.RADAR_RELATIVE).mkdir(parents=True)
        (root / dec.RADAR_RELATIVE / "2026-07-29.md").write_text(DAY, encoding="utf-8")
        (root / "wiki" / "Job Search" / "Companies").mkdir(parents=True)
        save_candidates(root / STORE_RELATIVE, [
            candidate("Globex", "1"),
            candidate("Initech", "2", ats="ashby", title="Senior Product Manager"),
            candidate("Umbrella Corp", "3", ats="ashby", title="AI adoption lead"),
        ], today="2026-07-29")
        return root

    def test_promotes_and_dismisses_the_ticked_roles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            summary = process_decisions(root, today="2026-07-29")
            self.assertEqual(summary["promoted"], ["Globex"])
            self.assertEqual(summary["dismissed"], ["Initech — Senior Product Manager"])
            self.assertEqual(summary["failed"], [])
            self.assertTrue((root / "Companies/Globex.md").exists())
            self.assertFalse((root / "Companies/Initech.md").exists())

    def test_untouched_role_stays_in_the_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            keys = {c.posting.key for c in load_candidates(root / STORE_RELATIVE)}
            self.assertEqual(keys, {"ashby:Umbrella Corp:3"})

    def test_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            second = process_decisions(root, today="2026-07-29")
            self.assertEqual(second, {"promoted": [], "dismissed": [], "failed": []})

    def test_handled_ticks_are_rewritten_as_plain_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            body = (root / dec.RADAR_RELATIVE / "2026-07-29.md").read_text(encoding="utf-8")
            self.assertIn("**Promoted**", body)
            self.assertIn("**Dismissed**", body)
            self.assertNotIn("- [x] Promote", body)

    def test_the_opposite_checkbox_is_removed_after_a_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            body = (root / dec.RADAR_RELATIVE / "2026-07-29.md").read_text(encoding="utf-8")
            self.assertNotIn("- [ ] Dismiss `greenhouse:Globex:1`", body)
            self.assertNotIn("- [ ] Promote `ashby:Initech:2`", body)

    def test_undecided_role_keeps_both_checkboxes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            body = (root / dec.RADAR_RELATIVE / "2026-07-29.md").read_text(encoding="utf-8")
            self.assertIn("- [ ] Promote `ashby:Umbrella Corp:3`", body)
            self.assertIn("- [ ] Dismiss `ashby:Umbrella Corp:3`", body)

    def test_a_key_missing_from_the_store_is_recorded_as_failed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            save_candidates(root / STORE_RELATIVE, [], today="2026-07-29")
            summary = process_decisions(root, today="2026-07-29")
            self.assertEqual(len(summary["failed"]), 2)
            body = (root / dec.RADAR_RELATIVE / "2026-07-29.md").read_text(encoding="utf-8")
            self.assertIn("FAILED", body)

    def test_promote_writes_a_resume_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._vault(tmp)
            process_decisions(root, today="2026-07-29")
            manifests = list((root / "Resumes/Manifests").glob("*.md"))
            self.assertEqual(len(manifests), 1)
            self.assertIn("globex", manifests[0].name.lower())


class StoreAccumulationTests(unittest.TestCase):
    """The store must outlive a run, or yesterday's roles become unpromotable."""

    def test_merge_keeps_earlier_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"
            merge_candidates(path, [candidate("Globex", "1")], today="2026-07-28")
            added = merge_candidates(path, [candidate("Initech", "2", ats="ashby")], today="2026-07-29")
            keys = {c.posting.key for c in load_candidates(path)}
            self.assertEqual(added, 1)
            self.assertEqual(keys, {"greenhouse:Globex:1", "ashby:Initech:2"})

    def test_merge_does_not_duplicate_or_clobber_an_existing_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"
            merge_candidates(path, [candidate("Globex", "1", score=80)], today="2026-07-28")
            added = merge_candidates(path, [candidate("Globex", "1", score=10)], today="2026-07-29")
            stored = load_candidates(path)
            self.assertEqual(added, 0)
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].score, 80)


if __name__ == "__main__":
    unittest.main()
