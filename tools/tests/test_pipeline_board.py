from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import pipeline_board


TODAY = date(2026, 3, 1)

PIPELINE_TEXT = """# Job Search Pipeline

| Company | Role | Stage | Size | Status | Last Contact | Next Action | Due |
|---------|------|-------|------|--------|--------------|-------------|-----|
| [Acme Robotics](Companies/Acme%20Robotics.md) | Senior Product Manager | Series B | ~250 | interview | 2026-02-24 | Prepare for onsite | 2026-03-05 |
| [Northwind Analytics](Companies/Northwind%20Analytics.md) | Staff PM, Data Platform | Series C | ~600 | screen | 2026-02-20 | Confirm screen | 2026-03-03 |
| [Globex](Companies/Globex.md) | PM, Platform | Series A | ~40 | outreach | 2026-02-10 | Send follow-up note | 2026-02-28 |
| [Initech](Companies/Initech.md) | Principal PM | Public | ~3000 | prospect | — | Research the role | — |

## Closed

| Company | Role | Outcome | Closed | Notes |
|---------|------|---------|--------|-------|
| [Umbrella Corp](Companies/Umbrella%20Corp.md) | Group PM | Rejected | 2026-02-12 | Internal candidate |
"""


def make_row(**overrides: object) -> pipeline_board.PipelineRow:
    defaults: dict[str, object] = {
        "company": "Acme Robotics",
        "role": "Senior Product Manager",
        "stage": "Series B",
        "status": "interview",
        "link_target": "Companies/Acme Robotics.md",
        "last_contact": None,
        "due_date": None,
        "next_action": "Prepare for onsite",
    }
    defaults.update(overrides)
    return pipeline_board.PipelineRow(**defaults)  # type: ignore[arg-type]


class ParsePipelineTest(unittest.TestCase):
    def _parse(self, text: str = PIPELINE_TEXT):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "PIPELINE.md"
        path.write_text(text, encoding="utf-8")
        return pipeline_board.parse_pipeline(path)

    def test_parses_live_rows_and_ignores_closed_section(self) -> None:
        rows, warnings = self._parse()
        self.assertEqual(warnings, [])
        self.assertEqual(
            [row.company for row in rows],
            ["Acme Robotics", "Northwind Analytics", "Globex", "Initech"],
        )
        acme = rows[0]
        self.assertEqual(acme.role, "Senior Product Manager")
        self.assertEqual(acme.status, "interview")
        self.assertEqual(acme.last_contact, date(2026, 2, 24))
        self.assertEqual(acme.due_date, date(2026, 3, 5))
        self.assertEqual(acme.link_target, "Companies/Acme Robotics.md")

    def test_dash_cells_parse_as_none(self) -> None:
        rows, _ = self._parse()
        initech = rows[3]
        self.assertIsNone(initech.last_contact)
        self.assertIsNone(initech.due_date)

    def test_unknown_status_warns_and_skips_row(self) -> None:
        text = PIPELINE_TEXT.replace("| interview |", "| ghosted |")
        rows, warnings = self._parse(text)
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(warnings), 1)
        self.assertIn("ghosted", warnings[0])

    def test_closed_status_in_live_table_warns_to_move_row(self) -> None:
        text = PIPELINE_TEXT.replace("| interview |", "| rejected |")
        rows, warnings = self._parse(text)
        self.assertEqual(len(rows), 3)
        self.assertIn("Closed", warnings[0])

    def test_row_without_company_link_warns_and_skips(self) -> None:
        text = PIPELINE_TEXT.replace(
            "[Globex](Companies/Globex.md)", "Globex"
        )
        rows, warnings = self._parse(text)
        self.assertEqual(len(rows), 3)
        self.assertIn("Globex", warnings[0])


class AssignColumnTest(unittest.TestCase):
    def test_status_maps_to_column(self) -> None:
        for status, column in [
            ("prospect", "prospect"),
            ("outreach", "outreach"),
            ("applied", "applied"),
            ("screen", "screen"),
            ("interview", "interview"),
            ("offer", "offer"),
            ("paused", "paused"),
        ]:
            self.assertEqual(
                pipeline_board.assign_column(make_row(status=status)), column
            )


class BoardModelTest(unittest.TestCase):
    def _model(self) -> dict:
        rows = [
            make_row(),
            make_row(
                company="Globex",
                role="PM, Platform",
                status="outreach",
                link_target="Companies/Globex.md",
                last_contact=date(2026, 2, 10),
                due_date=date(2026, 2, 28),
                next_action="Send follow-up note",
            ),
            make_row(
                company="Initech",
                role="Principal PM",
                status="prospect",
                link_target="Companies/Initech.md",
                next_action="Research the role",
            ),
        ]
        return pipeline_board.build_board_model(
            rows, warnings=[], today=TODAY, vault_name="job-search-os"
        )

    def test_columns_ordered_by_stage(self) -> None:
        model = self._model()
        self.assertEqual(
            [column["id"] for column in model["columns"]],
            ["prospect", "outreach", "applied", "screen", "interview", "offer", "paused"],
        )

    def test_priority_derived_from_status(self) -> None:
        model = self._model()
        by_id = {column["id"]: column for column in model["columns"]}
        self.assertEqual(by_id["interview"]["cards"][0]["priority"], "P0")
        self.assertEqual(by_id["outreach"]["cards"][0]["priority"], "P2")

    def test_overdue_and_stale_flags(self) -> None:
        model = self._model()
        by_id = {column["id"]: column for column in model["columns"]}
        globex = by_id["outreach"]["cards"][0]
        self.assertTrue(globex["overdue"])  # due 2026-02-28 < 2026-03-01
        self.assertTrue(globex["stale"])  # last contact 19 days ago

    def test_company_radar_and_health(self) -> None:
        model = self._model()
        radar = {entry["name"]: entry for entry in model["projects"]}
        self.assertEqual(
            set(radar), {"Acme Robotics", "Globex", "Initech"}
        )
        self.assertEqual(radar["Globex"]["health"], "At Risk")
        self.assertEqual(radar["Acme Robotics"]["health"], "Active")
        self.assertEqual(radar["Initech"]["health"], "Clear")

    def test_obsidian_uri_from_link_target(self) -> None:
        model = self._model()
        by_id = {column["id"]: column for column in model["columns"]}
        self.assertEqual(
            by_id["interview"]["cards"][0]["obsidianUri"],
            "obsidian://open?vault=job-search-os&file=Companies/Acme%20Robotics",
        )

    def test_stats_count_open_and_overdue(self) -> None:
        model = self._model()
        self.assertEqual(model["stats"]["open"], 3)
        self.assertEqual(model["stats"]["overdue"], 1)


class RenderHtmlTest(unittest.TestCase):
    def _model(self) -> dict:
        return pipeline_board.build_board_model(
            [make_row(role="Tricky </script> role")],
            warnings=[],
            today=TODAY,
            vault_name="job-search-os",
        )

    def test_standalone_html_with_escaped_payload(self) -> None:
        html = pipeline_board.render_html(self._model())
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        start = html.index("/*BOARD-DATA*/") + len("/*BOARD-DATA*/")
        end = html.index("/*END-BOARD-DATA*/")
        payload = json.loads(html[start:end].strip().rstrip(";"))
        self.assertEqual(payload["vault"], "job-search-os")
        self.assertNotIn("</script>", html[start:end])

    def test_no_external_resource_references(self) -> None:
        html = pipeline_board.render_html(self._model())
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)


class CliTest(unittest.TestCase):
    def _make_repo(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "PIPELINE.md").write_text(PIPELINE_TEXT, encoding="utf-8")
        return root

    def test_dry_run_prints_board_model_json(self) -> None:
        root = self._make_repo()
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            exit_code = pipeline_board.main(
                ["--root", str(root), "--date", "2026-03-01", "--dry-run"]
            )
        self.assertEqual(exit_code, 0)
        model = json.loads(stdout.getvalue())
        self.assertEqual(model["stats"]["open"], 4)

    def test_write_mode_creates_html(self) -> None:
        root = self._make_repo()
        destination = root / "out" / "dashboard.html"
        with redirect_stdout(io.StringIO()):
            exit_code = pipeline_board.main(
                ["--root", str(root), "--date", "2026-03-01", "--output", str(destination)]
            )
        self.assertEqual(exit_code, 0)
        content = destination.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("<!DOCTYPE html>"))
        self.assertIn("Acme Robotics", content)

    def test_missing_pipeline_errors(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            exit_code = pipeline_board.main(["--root", tmp.name, "--dry-run"])
        self.assertEqual(exit_code, 1)
        self.assertIn("PIPELINE.md", stderr.getvalue())

    def test_open_flag_opens_written_file(self) -> None:
        root = self._make_repo()
        destination = root / "out" / "dashboard.html"
        with mock.patch.object(pipeline_board.webbrowser, "open") as opened:
            with redirect_stdout(io.StringIO()):
                exit_code = pipeline_board.main(
                    [
                        "--root",
                        str(root),
                        "--date",
                        "2026-03-01",
                        "--output",
                        str(destination),
                        "--open",
                    ]
                )
        self.assertEqual(exit_code, 0)
        opened.assert_called_once_with(destination.resolve().as_uri())


if __name__ == "__main__":
    unittest.main()
