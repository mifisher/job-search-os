from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import resume_fork as rf

RESUMES_MD = """# Resume Library

## Active Versions

### A. AI Deployment Manager (primary)

**Doc:** [2026 Resume ADM Version](https://docs.google.com/document/d/BASELINE_A_ID/edit)

Some prose about version A.

### B. Product Management (generic)

**Doc:** [2026 Resume PM Version](https://docs.google.com/document/d/BASELINE_B_ID/edit)

## Per-Role Tailored Variants

### Someone — Some Role
**Doc:** [x](https://docs.google.com/document/d/VARIANT_ID/edit)
"""

BASELINE_TEXT = (
    "JORDAN A. RIVERA\n"
    "SUMMARY\nSenior product leader with 12+ years building things.\n"
    "EXPERIENCE\nACME ROBOTICS\n"
    "Rebuilt core engagement loops through user research.\n"
    "Launched AI-powered creator tools that reduced time-to-value 86%.\n"
    "SKILLS\nProduct Strategy | Monetization & GMV Growth | SQL\n"
)


def baseline_document(text=BASELINE_TEXT):
    """A minimal documents.get payload with one paragraph per line."""
    return {
        "body": {
            "content": [
                {"paragraph": {"elements": [{"textRun": {"content": line + "\n"}}]}}
                for line in text.splitlines()
            ]
        }
    }


class FakeExecutable:
    def __init__(self, value):
        self._value = value

    def execute(self):
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


class FakeDocs:
    def __init__(self, document, batch_response=None):
        self._document = document
        self._batch_response = batch_response
        self.batch_calls = []

    def documents(self):
        return self

    def get(self, documentId):
        return FakeExecutable(self._document)

    def batchUpdate(self, documentId, body):
        self.batch_calls.append((documentId, body))
        if self._batch_response is not None:
            return FakeExecutable(self._batch_response)
        replies = [
            {"replaceAllText": {"occurrencesChanged": 1}}
            for _ in body["requests"]
        ]
        return FakeExecutable({"replies": replies})


class FakeDrive:
    def files(self):
        return self

    def __init__(self, pdf=b"%PDF-1.7\n/Type /Pages\n/Type /Page\n", name_override=None):
        self._pdf = pdf
        self._name_override = name_override
        self.copy_calls = []

    def copy(self, fileId, body, fields=None):
        self.copy_calls.append((fileId, body))
        name = self._name_override if self._name_override else body.get("name")
        return FakeExecutable({"id": "NEW_DOC_ID", "name": name})

    def export(self, fileId, mimeType):
        if isinstance(self._pdf, Exception):
            return FakeExecutable(self._pdf)
        return FakeExecutable(self._pdf)


def repo(tmp, resumes_md=RESUMES_MD):
    root = Path(tmp)
    path = root / rf.RESUMES_MD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(resumes_md, encoding="utf-8")
    return root


def spec(**overrides):
    payload = {
        "baseline": "B",
        "company": "Globex",
        "role": "Group PM",
        "month": "July 2026",
        "replacements": [
            {"find": "Rebuilt core engagement loops through user research.",
             "replace": "Cut support ticket volume 31%."},
            {"find": "Monetization & GMV Growth", "replace": "AI & Automation Product"},
        ],
    }
    payload.update(overrides)
    return rf.parse_spec(payload)


class SpecTests(unittest.TestCase):
    def test_title_follows_the_naming_convention(self):
        self.assertEqual(spec().title, "Resume — Globex — Group PM — July 2026")

    def test_rejects_a_bad_baseline(self):
        with self.assertRaises(rf.ForkError):
            spec(baseline="C")

    def test_rejects_a_missing_key(self):
        with self.assertRaises(rf.ForkError):
            rf.parse_spec({"baseline": "B", "company": "X", "role": "Y", "month": "Z"})

    def test_rejects_an_empty_replacement_list(self):
        with self.assertRaises(rf.ForkError):
            spec(replacements=[])

    def test_rejects_a_replacement_missing_find_or_replace(self):
        with self.assertRaises(rf.ForkError):
            spec(replacements=[{"find": "x"}])
        with self.assertRaises(rf.ForkError):
            spec(replacements=[{"replace": "x"}])

    def test_rejects_duplicate_find_strings(self):
        # Two requests hunting the same text means the second is guaranteed to
        # report 0 occurrences and abort a fork that was actually fine.
        with self.assertRaises(rf.ForkError):
            spec(replacements=[{"find": "SQL", "replace": "a"}, {"find": "SQL", "replace": "b"}])

    def test_loads_from_a_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.json"
            path.write_text(json.dumps({
                "baseline": "A", "company": "Umbrella Corp", "role": "Lead", "month": "July 2026",
                "replacements": [{"find": "a", "replace": "b"}],
            }), encoding="utf-8")
            self.assertEqual(rf.load_spec(path).baseline, "A")


class BaselineIdTests(unittest.TestCase):
    def test_parses_both_baseline_ids_from_resumes_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            ids = rf.baseline_doc_ids(repo(tmp))
            self.assertEqual(ids, {"A": "BASELINE_A_ID", "B": "BASELINE_B_ID"})

    def test_does_not_pick_up_variant_doc_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertNotIn("VARIANT_ID", rf.baseline_doc_ids(repo(tmp)).values())

    def test_errors_when_a_baseline_has_no_doc_link(self):
        stripped = RESUMES_MD.replace(
            "**Doc:** [2026 Resume PM Version](https://docs.google.com/document/d/BASELINE_B_ID/edit)",
            "**Doc:** _to be created_")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(rf.ForkError) as ctx:
                rf.baseline_doc_ids(repo(tmp, stripped))
            self.assertIn("B", str(ctx.exception))

    def test_errors_when_headings_are_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(rf.ForkError):
                rf.baseline_doc_ids(repo(tmp, "# Nothing here\n"))

    def test_reads_the_real_resumes_md(self):
        ids = rf.baseline_doc_ids(ROOT)
        self.assertEqual(set(ids), {"A", "B"})
        for value in ids.values():
            self.assertGreater(len(value), 20)


class DocumentTextTests(unittest.TestCase):
    def test_flattens_paragraphs(self):
        self.assertIn("SKILLS", rf.document_text(baseline_document()))

    def test_reads_text_inside_tables(self):
        document = {"body": {"content": [
            {"table": {"tableRows": [{"tableCells": [
                {"content": [{"paragraph": {"elements": [
                    {"textRun": {"content": "inside a table"}}]}}]}]}]}}
        ]}}
        self.assertIn("inside a table", rf.document_text(document))

    def test_empty_document_is_safe(self):
        self.assertEqual(rf.document_text({}), "")


class CheckFindStringsTests(unittest.TestCase):
    def test_no_problems_when_every_string_matches_once(self):
        self.assertEqual(rf.check_find_strings(BASELINE_TEXT, spec().replacements), [])

    def test_reports_a_missing_string(self):
        problems = rf.check_find_strings(
            BASELINE_TEXT, spec(replacements=[{"find": "nowhere", "replace": "x"}]).replacements)
        self.assertEqual(len(problems), 1)
        self.assertIn("not found", problems[0])

    def test_reports_an_ambiguous_string(self):
        # A string appearing twice would be replaced in both places, silently
        # changing a bullet nobody meant to touch.
        text = "the same line\nthe same line\n"
        problems = rf.check_find_strings(
            text, spec(replacements=[{"find": "the same line", "replace": "x"}]).replacements)
        self.assertIn("matches 2 times", problems[0])


class PdfPageCountTests(unittest.TestCase):
    def test_counts_one_page(self):
        self.assertEqual(rf.count_pdf_pages(b"%PDF-1.7\n/Type /Pages\n/Type /Page\n"), 1)

    def test_counts_two_pages(self):
        self.assertEqual(
            rf.count_pdf_pages(b"%PDF-1.7\n/Type /Pages\n/Type /Page\n/Type /Page\n"), 2)

    def test_does_not_count_the_pages_node_as_a_page(self):
        self.assertIsNone(rf.count_pdf_pages(b"%PDF-1.7\n/Type /Pages\n"))

    def test_non_pdf_returns_none(self):
        self.assertIsNone(rf.count_pdf_pages(b"not a pdf"))


class BuildRequestsTests(unittest.TestCase):
    def test_emits_match_case_replace_all_text(self):
        requests = rf.build_requests(spec().replacements)
        self.assertEqual(len(requests), 2)
        first = requests[0]["replaceAllText"]
        self.assertTrue(first["containsText"]["matchCase"])
        self.assertEqual(first["replaceText"], "Cut support ticket volume 31%.")


class ForkTests(unittest.TestCase):
    def test_dry_run_validates_without_creating_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs, drive = FakeDocs(baseline_document()), FakeDrive()
            result = rf.fork_resume(spec(), repo_root=repo(tmp), docs=docs, drive=drive,
                                    dry_run=True)
            self.assertEqual(result.doc_id, "")
            self.assertEqual(drive.copy_calls, [])
            self.assertEqual(docs.batch_calls, [])

    def test_dry_run_fails_on_a_bad_find_string_before_copying(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive()
            with self.assertRaises(rf.ForkError) as ctx:
                rf.fork_resume(spec(replacements=[{"find": "nope", "replace": "x"}]),
                               repo_root=repo(tmp), docs=FakeDocs(baseline_document()),
                               drive=drive, dry_run=True)
            self.assertIn("nothing was created", str(ctx.exception))
            self.assertEqual(drive.copy_calls, [])

    def test_write_copies_the_right_baseline_and_applies_replacements(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs, drive = FakeDocs(baseline_document()), FakeDrive()
            result = rf.fork_resume(spec(), repo_root=repo(tmp), docs=docs, drive=drive,
                                    dry_run=False)
            self.assertEqual(drive.copy_calls[0][0], "BASELINE_B_ID")
            # Drive v3 names with `name`; `title` is v2 and is silently ignored.
            self.assertEqual(drive.copy_calls[0][1]["name"],
                             "Resume — Globex — Group PM — July 2026")
            self.assertNotIn("title", drive.copy_calls[0][1])
            self.assertEqual(result.doc_id, "NEW_DOC_ID")
            self.assertIn("NEW_DOC_ID", result.url)
            self.assertEqual([r.occurrences for r in result.replacements], [1, 1])

    def test_version_a_spec_copies_baseline_a(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive()
            rf.fork_resume(spec(baseline="A"), repo_root=repo(tmp),
                           docs=FakeDocs(baseline_document()), drive=drive, dry_run=False)
            self.assertEqual(drive.copy_calls[0][0], "BASELINE_A_ID")

    def test_folder_id_is_passed_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive()
            rf.fork_resume(spec(), repo_root=repo(tmp), docs=FakeDocs(baseline_document()),
                           drive=drive, dry_run=False, folder_id="FOLDER")
            self.assertEqual(drive.copy_calls[0][1]["parents"], ["FOLDER"])

    def test_zero_occurrences_aborts_and_names_the_doc(self):
        # This is the bug the browser workflow could not catch: a replacement
        # that silently did nothing.
        with tempfile.TemporaryDirectory() as tmp:
            docs = FakeDocs(baseline_document(), batch_response={"replies": [
                {"replaceAllText": {"occurrencesChanged": 1}},
                {"replaceAllText": {"occurrencesChanged": 0}},
            ]})
            with self.assertRaises(rf.ForkError) as ctx:
                rf.fork_resume(spec(), repo_root=repo(tmp), docs=docs, drive=FakeDrive(),
                               dry_run=False)
            message = str(ctx.exception)
            self.assertIn("0 occurrence(s)", message)
            self.assertIn("NEW_DOC_ID", message)

    def test_missing_replies_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = FakeDocs(baseline_document(), batch_response={"replies": []})
            with self.assertRaises(rf.ForkError) as ctx:
                rf.fork_resume(spec(), repo_root=repo(tmp), docs=docs, drive=FakeDrive(),
                               dry_run=False)
            self.assertIn("0 replies for 2 replacements", str(ctx.exception))

    def test_a_silently_ignored_title_field_is_caught(self):
        # Regression: the first live run sent the v2 `title` field, which Drive
        # v3 dropped without error, producing "Copy of 2026 Resume PM Version".
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive(name_override="Copy of 2026 Resume PM Version")
            with self.assertRaises(rf.ForkError) as ctx:
                rf.fork_resume(spec(), repo_root=repo(tmp),
                               docs=FakeDocs(baseline_document()), drive=drive, dry_run=False)
            message = str(ctx.exception)
            self.assertIn("Copy of 2026 Resume PM Version", message)
            self.assertIn("NEW_DOC_ID", message)

    def test_reports_one_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = rf.fork_resume(spec(), repo_root=repo(tmp),
                                    docs=FakeDocs(baseline_document()), drive=FakeDrive(),
                                    dry_run=False)
            self.assertEqual(result.pages, 1)

    def test_reports_two_pages_without_failing_the_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive(pdf=b"%PDF-1.7\n/Type /Pages\n/Type /Page\n/Type /Page\n")
            result = rf.fork_resume(spec(), repo_root=repo(tmp),
                                    docs=FakeDocs(baseline_document()), drive=drive,
                                    dry_run=False)
            self.assertEqual(result.pages, 2)

    def test_a_failed_pdf_export_does_not_fail_a_good_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = FakeDrive(pdf=OSError("export unavailable"))
            result = rf.fork_resume(spec(), repo_root=repo(tmp),
                                    docs=FakeDocs(baseline_document()), drive=drive,
                                    dry_run=False)
            self.assertEqual(result.doc_id, "NEW_DOC_ID")
            self.assertIsNone(result.pages)


class RealBaselineSanityTests(unittest.TestCase):
    """The replacements used on 2026-07-29 should still validate.

    Offline: uses the recorded baseline text rather than calling the API.
    """

    AFFIRM = [
        {"find": "Rebuilt core engagement loops through user research and usability redesign, "
                 "driving 10x WAU growth, 40% subscriber growth, and a 30-point lift in retention.",
         "replace": "Cut support ticket volume 31%."},
        {"find": "Launched AI-powered creator tools that reduced",
         "replace": "Launched AI-powered creator tools (model selection) that reduced"},
    ]

    BASELINE_B = (
        "Rebuilt core engagement loops through user research and usability redesign, driving "
        "10x WAU growth, 40% subscriber growth, and a 30-point lift in retention.\n"
        "Launched AI-powered creator tools that reduced time-to-value 86%.\n"
    )

    def test_the_affirm_replacements_validate_against_baseline_b_text(self):
        replacements = rf.parse_spec({
            "baseline": "B", "company": "Globex", "role": "Group PM", "month": "July 2026",
            "replacements": self.AFFIRM,
        }).replacements
        self.assertEqual(rf.check_find_strings(self.BASELINE_B, replacements), [])


if __name__ == "__main__":
    unittest.main()
