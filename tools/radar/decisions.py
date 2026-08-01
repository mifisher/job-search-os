"""Read Promote / Dismiss ticks out of the day records and act on them.

A ticked checkbox in markdown does not execute anything on its own — something
has to read it. That is this module. It scans every day file for ticked boxes,
performs the action, and rewrites the line so the file records what happened
and a second run cannot repeat it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

RADAR_RELATIVE = Path("Radar")

# Matches a ticked Promote/Dismiss line, capturing the key in backticks.
_TICKED = re.compile(
    r"^(?P<indent>\s*)- \[[xX]\]\s+(?P<action>Promote|Dismiss)\s+`(?P<key>[^`]+)`\s*$"
)
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")

PAST_TENSE = {"promote": "Promoted", "dismiss": "Dismissed"}


@dataclass
class Decision:
    action: str  # "promote" | "dismiss"
    key: str
    path: Path
    line_number: int


def day_files(radar_dir: Path) -> list[Path]:
    """Every day record, oldest first, so older decisions are honoured first."""
    if not radar_dir.exists():
        return []
    return sorted(p for p in radar_dir.iterdir() if _DAY_FILE.match(p.name))


def find_decisions(radar_dir: Path) -> list[Decision]:
    """Collect every ticked Promote/Dismiss across all day records."""
    decisions = []
    for path in day_files(radar_dir):
        for index, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            match = _TICKED.match(line)
            if match:
                decisions.append(
                    Decision(
                        action=match.group("action").lower(),
                        key=match.group("key"),
                        path=path,
                        line_number=index,
                    )
                )
    return decisions


def mark_done(path: Path, key: str, action: str, outcome: str) -> None:
    """Rewrite the ticked line so the file records the result.

    Turning the checkbox into plain text is what makes `process` idempotent —
    a second run finds nothing left to do.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    changed = False
    for index, line in enumerate(lines):
        match = _TICKED.match(line)
        if not match or match.group("key") != key:
            continue
        if match.group("action").lower() != action:
            continue
        lines[index] = f"{match.group('indent')}**{PAST_TENSE[action]}** — {outcome}"
        changed = True
    if changed:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def clear_counterpart(path: Path, key: str, keep: str) -> None:
    """Drop the opposite checkbox once a decision is made.

    Leaving a live 'Dismiss' box under a role that was just promoted invites a
    contradictory second decision.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    other = "dismiss" if keep == "promote" else "promote"
    kept = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- [ ]") and f"`{key}`" in stripped:
            if stripped.lower().startswith(f"- [ ] {other}"):
                continue
        kept.append(line)
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")


def dedupe(decisions: Iterable[Decision]) -> list[Decision]:
    """One decision per key. Promote wins if both are ticked — the safer error
    is a company file you can delete, not a role silently discarded."""
    by_key: dict[str, Decision] = {}
    for decision in decisions:
        existing = by_key.get(decision.key)
        if existing is None or (existing.action == "dismiss" and decision.action == "promote"):
            by_key[decision.key] = decision
    return list(by_key.values())
