"""Generate a read-only Kanban dashboard from PIPELINE.md.

Reads the live table in ``PIPELINE.md`` (one row per active track, per the
conventions in ``AGENTS.md``) and renders a self-contained HTML board at
``tools/dashboard.html``: one column per pipeline stage, a per-company radar
strip, priority and search filters, and cards that deep-link to the company
file in Obsidian. Rows under the ``## Closed`` section are ignored — the
board only ever shows open work.

The dashboard is a build artifact, not a source of truth: it is gitignored,
the Markdown stays canonical, and nothing is ever written back. Regenerate
any time with::

    python3 tools/pipeline_board.py --open

Python 3 standard library only. No network access; the HTML works offline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import webbrowser
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Sequence
from urllib.parse import quote, unquote

DUE_SOON_DAYS = 3
STALE_CONTACT_DAYS = 14

COLUMNS: tuple[tuple[str, str], ...] = (
    ("prospect", "Prospect"),
    ("outreach", "Outreach"),
    ("applied", "Applied"),
    ("screen", "Screen"),
    ("interview", "\U0001f3af Interview"),
    ("offer", "Offer"),
    ("paused", "Paused"),
)

LIVE_STATUSES = {column_id for column_id, _ in COLUMNS}
CLOSED_STATUSES = {"closed", "rejected", "withdrawn"}

# Priority is derived from stage: the deeper the process, the hotter the track.
STATUS_PRIORITY = {
    "offer": "P0",
    "interview": "P0",
    "screen": "P1",
    "applied": "P1",
    "outreach": "P2",
    "prospect": "P2",
    "paused": "P3",
}

REQUIRED_HEADERS = ("company", "role", "status", "next action")

COMPANY_PALETTE: tuple[str, ...] = (
    "#5d7de0",
    "#e0a05d",
    "#7dc95e",
    "#5dbde0",
    "#a05de0",
    "#e05d5d",
    "#5de0c0",
    "#e05db8",
    "#c9c95e",
    "#8a9aa8",
)


@dataclass(frozen=True)
class PipelineRow:
    company: str
    role: str
    stage: str | None
    status: str
    link_target: str  # repo-relative path to the company file
    last_contact: date | None
    due_date: date | None
    next_action: str | None


def parse_pipeline(path: Path) -> tuple[list[PipelineRow], list[str]]:
    """Parse the live pipeline table. Returns (rows, warnings)."""
    text = path.read_text(encoding="utf-8")
    live_text = re.split(r"^##\s+Closed\s*$", text, flags=re.MULTILINE)[0]

    table_lines = [
        line for line in live_text.splitlines() if line.lstrip().startswith("|")
    ]
    if len(table_lines) < 2:
        return [], [f"{path.name}: no pipeline table found"]

    headers = [cell.strip().lower() for cell in _split_row(table_lines[0])]
    header_map = {header: index for index, header in enumerate(headers)}
    missing_headers = [h for h in REQUIRED_HEADERS if h not in header_map]
    if missing_headers:
        return [], [
            f"{path.name}: pipeline table is missing column(s): "
            + ", ".join(missing_headers)
        ]

    rows: list[PipelineRow] = []
    warnings: list[str] = []
    for line in table_lines[1:]:
        cells = _split_row(line)
        if _is_separator(cells) or all(not cell.strip() for cell in cells):
            continue

        def cell(name: str) -> str:
            index = header_map.get(name)
            if index is None or index >= len(cells):
                return ""
            return cells[index].strip()

        company_cell = cell("company")
        link = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", company_cell)
        if link is None:
            warnings.append(
                f"{path.name}: row for '{company_cell}' has no company file link — skipped"
            )
            continue
        company, link_target = link.group(1), unquote(link.group(2))

        status = cell("status").lower()
        if status in CLOSED_STATUSES:
            warnings.append(
                f"{path.name}: {company} has status '{status}' — move the row to the ## Closed section"
            )
            continue
        if status not in LIVE_STATUSES:
            warnings.append(
                f"{path.name}: {company} has unknown status '{status}' — skipped"
            )
            continue

        rows.append(
            PipelineRow(
                company=company,
                role=cell("role"),
                stage=cell("stage") or None,
                status=status,
                link_target=link_target,
                last_contact=_parse_date(cell("last contact"), company, path, warnings),
                due_date=_parse_date(cell("due"), company, path, warnings),
                next_action=_clean(cell("next action")) or None,
            )
        )
    return rows, warnings


def assign_column(row: PipelineRow) -> str:
    return row.status


def obsidian_uri(link_target: str, vault_name: str) -> str:
    file_param = link_target[:-3] if link_target.endswith(".md") else link_target
    return (
        "obsidian://open?vault="
        + quote(vault_name, safe="")
        + "&file="
        + quote(file_param, safe="/")
    )


def card_payload(
    row: PipelineRow, today: date, vault_name: str, color: str
) -> dict[str, object]:
    due = row.due_date
    stale = (
        row.last_contact is not None
        and (today - row.last_contact).days >= STALE_CONTACT_DAYS
        and row.status not in {"prospect", "paused"}
    )
    return {
        "title": row.role,
        "project": row.company,
        "color": color,
        "priority": STATUS_PRIORITY[row.status],
        "due": due.isoformat() if due is not None else None,
        "overdue": due is not None and due < today,
        "dueSoon": due is not None and today <= due <= today + timedelta(days=DUE_SOON_DAYS),
        "stale": stale,
        "estimatedTime": None,
        "nextAction": row.next_action,
        "obsidianUri": obsidian_uri(row.link_target, vault_name),
    }


def build_board_model(
    rows: Sequence[PipelineRow],
    warnings: Sequence[str],
    today: date,
    vault_name: str,
) -> dict[str, object]:
    companies: list[str] = []
    for row in rows:
        if row.company not in companies:
            companies.append(row.company)
    colors = {
        company: COMPANY_PALETTE[index % len(COMPANY_PALETTE)]
        for index, company in enumerate(companies)
    }

    ordered = sorted(
        rows,
        key=lambda row: (
            row.due_date if row.due_date is not None else date.max,
            row.company.lower(),
        ),
    )

    column_cards: dict[str, list[dict[str, object]]] = {
        column_id: [] for column_id, _ in COLUMNS
    }
    for row in ordered:
        column_cards[assign_column(row)].append(
            card_payload(row, today, vault_name, colors[row.company])
        )

    overdue_count = sum(
        1 for row in rows if row.due_date is not None and row.due_date < today
    )

    projects = [
        {
            "name": company,
            "color": colors[company],
            "health": _company_health(
                [row for row in rows if row.company == company], today
            ),
            "openCount": sum(1 for row in rows if row.company == company),
            "nearestDate": _nearest_date(
                [row for row in rows if row.company == company], today
            ),
        }
        for company in companies
    ]

    return {
        "generated": today.isoformat(),
        "vault": vault_name,
        "stats": {"open": len(rows), "overdue": overdue_count},
        "projects": projects,
        "columns": [
            {"id": column_id, "title": title, "cards": column_cards[column_id]}
            for column_id, title in COLUMNS
        ],
        "warnings": list(warnings),
    }


def render_html(model: dict[str, object]) -> str:
    payload = json.dumps(model, ensure_ascii=False).replace("</", "<\\/")
    return _TEMPLATE.replace("__BOARD_DATA__", payload)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a read-only Kanban dashboard from PIPELINE.md."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root containing PIPELINE.md (default: this repo).",
    )
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=date.today(),
        help="Generation date in YYYY-MM-DD format (default: today).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination HTML file (default: tools/dashboard.html).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the board model as JSON without writing HTML.",
    )
    parser.add_argument(
        "--open",
        dest="open_browser",
        action="store_true",
        help="Open the dashboard in the default browser after writing.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    pipeline_path = args.root / "PIPELINE.md"
    if not pipeline_path.is_file():
        sys.stderr.write(f"PIPELINE.md not found under {args.root}\n")
        return 1

    rows, warnings = parse_pipeline(pipeline_path)
    model = build_board_model(
        rows,
        warnings=warnings,
        today=args.date,
        vault_name=args.root.resolve().name,
    )

    if args.dry_run:
        sys.stdout.write(json.dumps(model, indent=2, ensure_ascii=False) + "\n")
        return 0

    destination = (
        args.output
        if args.output is not None
        else Path(__file__).resolve().parent / "dashboard.html"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(render_html(model), encoding="utf-8")
    sys.stdout.write(f"Wrote {destination}\n")
    if args.open_browser:
        webbrowser.open(destination.resolve().as_uri())
    return 0


def _split_row(line: str) -> list[str]:
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator(cells: Sequence[str]) -> bool:
    return all(re.fullmatch(r":?-{2,}:?", cell.strip()) for cell in cells if cell.strip())


def _parse_date(
    value: str, company: str, source: Path, warnings: list[str]
) -> date | None:
    cleaned = value.strip()
    if not cleaned or cleaned in {"—", "-", "–"}:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        warnings.append(
            f"{source.name}: {company} has an invalid date '{cleaned}' — ignored"
        )
        return None


def _clean(value: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", value).strip()


def _company_health(rows: Sequence[PipelineRow], today: date) -> str:
    def is_stale(row: PipelineRow) -> bool:
        return (
            row.last_contact is not None
            and (today - row.last_contact).days >= STALE_CONTACT_DAYS
            and row.status not in {"prospect", "paused"}
        )

    if any(
        (row.due_date is not None and row.due_date < today) or is_stale(row)
        for row in rows
    ):
        return "At Risk"
    if any(row.status in {"interview", "offer", "outreach"} for row in rows):
        return "Active"
    if any(row.status in {"screen", "applied"} for row in rows):
        return "Waiting"
    return "Clear"


def _nearest_date(rows: Sequence[PipelineRow], today: date) -> str | None:
    dates = [row.due_date for row in rows if row.due_date is not None]
    if not dates:
        return None
    upcoming = [value for value in dates if value >= today]
    nearest = min(upcoming) if upcoming else max(dates)
    return nearest.isoformat()


_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Job Search Pipeline</title>
<style>
:root {
  --bg: #10141a; --panel: #171d26; --card: #1f2733; --card-hover: #26303f;
  --text: #e8ebf0; --muted: #8a94a6; --line: #2b3442;
  --red: #e05d5d; --amber: #e0a05d; --green: #7dc95e; --blue: #5dbde0;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
}
a { color: inherit; }
header {
  position: sticky; top: 0; z-index: 3; background: var(--bg);
  border-bottom: 1px solid var(--line); padding: 14px 20px 10px;
}
.header-row { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; }
h1 { font-size: 17px; margin: 0; letter-spacing: 0.2px; }
.meta { color: var(--muted); font-size: 12px; }
.meta b { color: var(--text); }
.meta .overdue-count { color: var(--red); font-weight: 600; }
#search {
  margin-left: auto; background: var(--panel); color: var(--text);
  border: 1px solid var(--line); border-radius: 8px; padding: 6px 12px;
  font-size: 13px; width: 220px; outline: none;
}
#search:focus { border-color: var(--blue); }
.filter-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; align-items: center; }
.chip {
  border: 1px solid var(--line); background: var(--panel); color: var(--muted);
  border-radius: 999px; padding: 3px 11px; font-size: 12px; cursor: pointer;
  display: inline-flex; align-items: center; gap: 6px; user-select: none;
}
.chip .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
.chip.active { color: var(--text); border-color: currentColor; }
.chip.prio.active { background: var(--card); }
.chip-label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.8px; margin-right: 2px; }
#radar { display: flex; gap: 10px; overflow-x: auto; padding: 12px 20px 4px; }
.radar-card {
  min-width: 165px; background: var(--panel); border: 1px solid var(--line);
  border-radius: 10px; padding: 10px 12px; cursor: pointer; flex: 0 0 auto;
  border-top: 3px solid var(--line);
}
.radar-card.selected { background: var(--card); border-color: var(--muted); }
.radar-name { font-weight: 600; font-size: 13px; margin-bottom: 4px; }
.radar-meta { color: var(--muted); font-size: 11.5px; display: flex; gap: 8px; }
.health { font-weight: 600; }
.health.at-risk { color: var(--red); }
.health.waiting { color: var(--amber); }
.health.active { color: var(--blue); }
.health.clear { color: var(--green); }
#board {
  display: grid; grid-auto-flow: column; grid-auto-columns: minmax(265px, 1fr);
  gap: 12px; padding: 12px 20px 24px; overflow-x: auto; align-items: start;
}
.column {
  background: var(--panel); border: 1px solid var(--line); border-radius: 12px;
  display: flex; flex-direction: column; max-height: calc(100vh - 235px);
}
.column-header {
  padding: 10px 12px 8px; font-weight: 700; font-size: 13px;
  display: flex; justify-content: space-between; align-items: baseline;
  border-bottom: 1px solid var(--line);
}
.count { color: var(--muted); font-weight: 500; font-size: 12px; }
.cards { overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.empty { color: var(--muted); font-size: 12px; text-align: center; padding: 14px 6px; }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: 10px;
  padding: 9px 11px; border-left: 3px solid var(--line);
}
.card:hover { background: var(--card-hover); }
.card-title { font-weight: 600; font-size: 13px; text-decoration: none; display: block; }
.card-title:hover { text-decoration: underline; }
.badges { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 7px; align-items: center; }
.badge {
  font-size: 10.5px; font-weight: 700; border-radius: 5px; padding: 1.5px 6px;
  letter-spacing: 0.3px;
}
.badge.prio-P0 { background: #462323; color: #ff9d9d; }
.badge.prio-P1 { background: #453421; color: #ffcf99; }
.badge.prio-P2 { background: #1f3446; color: #9dd4ff; }
.badge.prio-P3 { background: #2b3442; color: #aab4c4; }
.badge.project { color: #0e1116; }
.badge.due { background: #2b3442; color: var(--muted); font-weight: 600; }
.badge.due.overdue { background: #462323; color: #ff9d9d; }
.badge.due.soon { background: #453421; color: #ffcf99; }
.badge.stale { background: #3a2b46; color: #d4a9ff; }
.badge.time { background: transparent; color: var(--muted); font-weight: 500; }
.next-action { color: var(--muted); font-size: 12px; margin-top: 6px; }
.next-action b { color: var(--text); font-weight: 600; }
#warnings-wrap { padding: 0 20px 30px; }
details { color: var(--muted); font-size: 12.5px; }
summary { cursor: pointer; user-select: none; }
#warnings li { margin: 3px 0; }
.board-empty { padding: 40px 20px; text-align: center; color: var(--muted); }
</style>
</head>
<body>
<header>
  <div class="header-row">
    <h1>Job Search Pipeline</h1>
    <span class="meta" id="stats"></span>
    <input id="search" type="search" placeholder="Search roles&hellip;">
  </div>
  <div class="filter-row" id="prio-filters"><span class="chip-label">Priority</span></div>
</header>
<div id="radar"></div>
<main id="board"></main>
<div id="warnings-wrap">
  <details id="warnings-details">
    <summary id="warnings-summary"></summary>
    <ul id="warnings"></ul>
  </details>
</div>
<script>
const DATA = /*BOARD-DATA*/__BOARD_DATA__/*END-BOARD-DATA*/;

const state = { projects: new Set(), priorities: new Set(), query: "" };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function cardMatches(card) {
  if (state.projects.size && !state.projects.has(card.project)) return false;
  if (state.priorities.size && !state.priorities.has(card.priority)) return false;
  if (state.query) {
    const haystack = (card.title + " " + (card.nextAction || "") + " " + card.project).toLowerCase();
    if (!haystack.includes(state.query)) return false;
  }
  return true;
}

function renderStats() {
  const stats = document.getElementById("stats");
  stats.innerHTML = "";
  stats.append("Generated " + DATA.generated + " \\u00b7 ");
  const open = el("b", "", String(DATA.stats.open));
  stats.append(open, " open \\u00b7 ");
  const overdue = el("span", "overdue-count", String(DATA.stats.overdue));
  stats.append(overdue, " overdue");
}

function renderRadar() {
  const radar = document.getElementById("radar");
  radar.innerHTML = "";
  for (const project of DATA.projects) {
    const card = el("div", "radar-card");
    card.style.borderTopColor = project.color;
    if (state.projects.has(project.name)) card.classList.add("selected");
    card.append(el("div", "radar-name", project.name));
    const meta = el("div", "radar-meta");
    const healthClass = "health " + project.health.toLowerCase().replace(/\\s+/g, "-");
    meta.append(el("span", healthClass, project.health));
    meta.append(el("span", "", project.openCount + " open"));
    if (project.nearestDate) meta.append(el("span", "", "\\u23f0 " + project.nearestDate));
    card.append(meta);
    card.addEventListener("click", () => {
      toggle(state.projects, project.name);
      render();
    });
    radar.append(card);
  }
}

function toggle(set, value) {
  if (set.has(value)) set.delete(value); else set.add(value);
}

function renderPriorityFilters() {
  const row = document.getElementById("prio-filters");
  while (row.children.length > 1) row.removeChild(row.lastChild);
  for (const priority of ["P0", "P1", "P2", "P3"]) {
    const chip = el("button", "chip prio", priority);
    if (state.priorities.has(priority)) chip.classList.add("active");
    chip.addEventListener("click", () => {
      toggle(state.priorities, priority);
      render();
    });
    row.append(chip);
  }
}

function renderCard(card) {
  const node = el("div", "card");
  node.style.borderLeftColor = card.color;
  const title = el("a", "card-title", card.title);
  title.href = card.obsidianUri;
  node.append(title);
  const badges = el("div", "badges");
  const project = el("span", "badge project", card.project);
  project.style.background = card.color;
  badges.append(project);
  badges.append(el("span", "badge prio-" + card.priority, card.priority));
  if (card.due) {
    let dueClass = "badge due";
    if (card.overdue) dueClass += " overdue";
    else if (card.dueSoon) dueClass += " soon";
    const label = (card.overdue ? "\\u26a0 " : "") + card.due;
    badges.append(el("span", dueClass, label));
  }
  if (card.stale) badges.append(el("span", "badge stale", "stale"));
  if (card.estimatedTime) badges.append(el("span", "badge time", card.estimatedTime + "m"));
  node.append(badges);
  if (card.nextAction) {
    const next = el("div", "next-action");
    next.append(el("b", "", "Next: "));
    next.append(card.nextAction);
    node.append(next);
  }
  return node;
}

function renderBoard() {
  const board = document.getElementById("board");
  board.innerHTML = "";
  let visibleTotal = 0;
  for (const column of DATA.columns) {
    const visible = column.cards.filter(cardMatches);
    visibleTotal += visible.length;
    const node = el("section", "column");
    const header = el("div", "column-header");
    header.append(el("span", "", column.title));
    header.append(el("span", "count", visible.length + "/" + column.cards.length));
    node.append(header);
    const cards = el("div", "cards");
    if (!visible.length) {
      cards.append(el("div", "empty", column.cards.length ? "Filtered out" : "Nothing here"));
    }
    for (const card of visible) cards.append(renderCard(card));
    node.append(cards);
    board.append(node);
  }
  if (!visibleTotal && (state.projects.size || state.priorities.size || state.query)) {
    board.append(el("div", "board-empty", "No cards match the current filters."));
  }
}

function renderWarnings() {
  const summary = document.getElementById("warnings-summary");
  summary.textContent = "\\u26a0 " + DATA.warnings.length + " data warning" + (DATA.warnings.length === 1 ? "" : "s");
  const list = document.getElementById("warnings");
  list.innerHTML = "";
  for (const warning of DATA.warnings) list.append(el("li", "", warning));
  document.getElementById("warnings-details").style.display = DATA.warnings.length ? "" : "none";
}

function render() {
  renderStats();
  renderRadar();
  renderPriorityFilters();
  renderBoard();
  renderWarnings();
}

document.getElementById("search").addEventListener("input", (event) => {
  state.query = event.target.value.trim().toLowerCase();
  renderBoard();
});

render();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
