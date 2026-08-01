"""Persistence for the seen-set.

Kept as TSV so git diffs stay readable — the vault auto-commits every 60
seconds and an opaque blob would make every run look like a rewrite.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from radar.models import Posting


def load_seen(path: Path) -> set[str]:
    """Return every posting key recorded so far. Missing file means nothing seen."""
    if not path.exists():
        return set()
    keys = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        keys.add(line.split("\t", 1)[0])
    return keys


def record_seen(path: Path, postings: Iterable[Posting], today: str) -> int:
    """Append postings not already recorded. Existing first_seen dates survive.

    Returns how many new rows were written.
    """
    known = load_seen(path)
    rows = []
    for posting in postings:
        if posting.key in known:
            continue
        known.add(posting.key)
        title = (posting.title or "").replace("\t", " ").replace("\n", " ")
        rows.append(f"{posting.key}\t{today}\t{title}")
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(rows) + "\n")
    return len(rows)


def filter_unseen(postings: Iterable[Posting], seen: set[str]) -> list[Posting]:
    """Drop anything already in the seen-set."""
    return [posting for posting in postings if posting.key not in seen]
