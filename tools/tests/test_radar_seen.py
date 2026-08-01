from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.models import Posting
from radar.seen import filter_unseen, load_seen, record_seen


def posting(job_id, title="Principal Product Manager"):
    return Posting(ats="greenhouse", company="Acme", job_id=job_id, title=title,
                   location="Remote - US", url=f"https://x.co/{job_id}")


class SeenTests(unittest.TestCase):
    def test_load_returns_empty_set_when_file_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_seen(Path(tmp) / "missing.tsv"), set())

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            record_seen(path, [posting("1"), posting("2")], today="2026-07-29")
            self.assertEqual(load_seen(path), {"greenhouse:Acme:1", "greenhouse:Acme:2"})

    def test_record_appends_without_losing_earlier_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            record_seen(path, [posting("1")], today="2026-07-29")
            record_seen(path, [posting("2")], today="2026-07-30")
            self.assertEqual(load_seen(path), {"greenhouse:Acme:1", "greenhouse:Acme:2"})

    def test_record_does_not_duplicate_an_existing_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            record_seen(path, [posting("1")], today="2026-07-29")
            written = record_seen(path, [posting("1")], today="2026-07-30")
            lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(written, 0)
            self.assertEqual(len(lines), 1)
            self.assertIn("2026-07-29", lines[0])

    def test_record_returns_the_number_of_new_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            self.assertEqual(record_seen(path, [posting("1"), posting("2")], "2026-07-29"), 2)

    def test_duplicates_within_one_batch_are_written_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            record_seen(path, [posting("1"), posting("1")], today="2026-07-29")
            lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)

    def test_tabs_and_newlines_in_titles_do_not_corrupt_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seen.tsv"
            record_seen(path, [posting("1", "Principal\tProduct\nManager")], today="2026-07-29")
            self.assertEqual(load_seen(path), {"greenhouse:Acme:1"})
            lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1)

    def test_creates_parent_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "deeper" / "seen.tsv"
            record_seen(path, [posting("1")], today="2026-07-29")
            self.assertTrue(path.exists())

    def test_filter_unseen_keeps_only_new_postings(self):
        unseen = filter_unseen([posting("1"), posting("2")], {"greenhouse:Acme:1"})
        self.assertEqual([p.job_id for p in unseen], ["2"])


if __name__ == "__main__":
    unittest.main()
