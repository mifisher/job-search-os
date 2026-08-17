"""Output-level gates: attribution, metadata, and duplicates.

These three checks run on the *rendered candidate set* rather than on a
function's return value, which is the point of them. A unit suite can be
entirely green while the briefing a human actually reads contains the same
role three times, a confident score for an employer nobody can name, and a
rationale crediting the candidate with work they did somewhere else.

1. `metadata_defect` — job boards return placeholder employers. Adzuna sends
   the literal string `UNAVAILABLE` when a listing hides its company, and
   others send "Confidential". A posting whose company or title never resolved
   is quarantined before scoring: a score is a statement about a specific role
   at a specific employer, and without both it is not wrong so much as
   meaningless. A model handed `UNAVAILABLE` still writes a confident
   paragraph about it.

2. `collapse_duplicates` — the seen-set keys on `ats:company:job_id`, which
   cannot tell that "Globex Corporation, N.A.", "G.L.O.B.E.X.", and "Globex"
   are one employer posting one role under three ids. Identity has to be
   reconstructed from the name and the destination url instead.

3. `validate_attribution` — the interesting one. See `Ledger` below.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from radar.models import Candidate, Posting

# ── Metadata gate ───────────────────────────────────────────────────

# Values a board hands back when it has nothing. These are not company names,
# and treating them as one is how a hidden employer gets a fit narrative.
PLACEHOLDERS = frozenset({
    "", "-", "--", "n/a", "na", "none", "null", "tbd", "unknown", "unavailable",
    "not specified", "not available", "undisclosed", "confidential",
    "confidential company", "private", "company confidential", "employer confidential",
})


def _placeholder(value: str) -> bool:
    cleaned = re.sub(r"[^a-z0-9/ ]", "", (value or "").strip().lower()).strip()
    return cleaned in PLACEHOLDERS


def metadata_defect(posting: Posting) -> str | None:
    """Return why a posting cannot be scored, or None when it is well-formed.

    The url check belongs here for the same reason as the other two: a role
    with no destination cannot be reviewed, applied to, or verified later.
    """
    if _placeholder(posting.company):
        return "company did not resolve"
    if _placeholder(posting.title):
        return "title did not resolve"
    if not (posting.url or "").strip():
        return "no destination url"
    return None


def partition_by_metadata(
    candidates: Iterable[Candidate],
) -> tuple[list[Candidate], list[tuple[Candidate, str]]]:
    """Split candidates into (scoreable, quarantined-with-reason)."""
    clean: list[Candidate] = []
    quarantined: list[tuple[Candidate, str]] = []
    for candidate in candidates:
        defect = metadata_defect(candidate.posting)
        if defect:
            quarantined.append((candidate, defect))
        else:
            clean.append(candidate)
    return clean, quarantined


# ── Duplicate collapse ──────────────────────────────────────────────

# Dropped before comparing names. "Bank" and "Group" are here because
# "Globex Bank, N.A." has to reduce to the same token as "Globex"; they carry
# no identity on their own.
_LEGAL_SUFFIXES = frozenset({
    "inc", "incorporated", "llc", "llp", "ltd", "limited", "corp", "corporation",
    "co", "company", "plc", "sa", "ag", "gmbh", "bv", "nv", "na", "pte", "pty",
    "holdings", "group", "bank", "the",
})

_WORD = re.compile(r"[a-z0-9]+")
# Two passes, not one alternation: `[^a-z0-9]+` is greedy enough to swallow the
# opening paren from the left, after which the parenthetical alternative can
# never match and "(Denver)" survives as "denver".
_PARENTHETICAL = re.compile(r"\(.*?\)")
_TITLE_NOISE = re.compile(r"[^a-z0-9]+")
_TRACKING = re.compile(r"^(utm_|gclid|fbclid|ref|source|src|campaign)", re.I)


def normalize_company(name: str) -> str:
    """Reduce a company display name to an identity token.

    Punctuation and spacing carry no information here — "G.L.O.B.E.X." and
    "Globex" are the same employer typed two ways — so both are dropped and the
    remaining words are joined.
    """
    words = _WORD.findall((name or "").lower())
    # "N.A." tokenizes to ["n", "a"], which no suffix entry matches. Rejoin
    # runs of single letters first so it reduces to the "na" the list knows.
    merged: list[str] = []
    for word in words:
        if len(word) == 1 and merged and len(merged[-1]) <= 2 and merged[-1].isalpha():
            merged[-1] += word
        else:
            merged.append(word)
    kept = [word for word in merged if word not in _LEGAL_SUFFIXES]
    return "".join(kept or merged)


def same_company(left: str, right: str) -> bool:
    """True when two display names denote one employer.

    Prefix containment is the rule that catches the real case: "Globex"
    normalizes to `globex` and "Globex Worldwide" to `globexworldwide`, and no
    exact comparison will ever join them. It is deliberately loose, and safe
    only because callers pair it with an exact title match — collapsing two
    different roles would hide one, while collapsing two spellings of one role
    is the entire point. It will also join a parent to its subsidiary
    ("Contoso" to "Contoso Health"), which is why every collapse is recorded
    rather than discarded.
    """
    a, b = normalize_company(left), normalize_company(right)
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def normalize_title(title: str) -> str:
    """Reduce a title for comparison. Parentheticals are location noise."""
    return _TITLE_NOISE.sub("", _PARENTHETICAL.sub("", (title or "").lower()))


def canonical_url(url: str) -> str:
    """Strip tracking parameters so one destination compares equal to itself."""
    text = (url or "").strip()
    if "?" not in text:
        return text.rstrip("/")
    base, _, query = text.partition("?")
    kept = [
        part for part in query.split("&")
        if part and not _TRACKING.match(part.split("=", 1)[0])
    ]
    return (base.rstrip("/") + ("?" + "&".join(kept) if kept else ""))


@dataclass(frozen=True)
class Duplicate:
    """One dropped candidate and the key of the candidate it folded into."""

    candidate: Candidate
    kept_key: str


def collapse_duplicates(
    candidates: Sequence[Candidate],
) -> tuple[list[Candidate], list[Duplicate]]:
    """Fold repeats of one role into the best-scored copy.

    Two candidates are the same role when their titles normalize equal AND
    either their destination urls match or their company names denote one
    employer. Input order is preserved for whatever survives, so a caller that
    sorted by score keeps that sort.
    """
    kept: list[Candidate] = []
    dropped: list[Duplicate] = []
    for candidate in candidates:
        posting = candidate.posting
        title = normalize_title(posting.title)
        url = canonical_url(posting.url)
        match = None
        for existing in kept:
            if normalize_title(existing.posting.title) != title:
                continue
            if (url and canonical_url(existing.posting.url) == url) or same_company(
                existing.posting.company, posting.company
            ):
                match = existing
                break
        if match is None:
            kept.append(candidate)
            continue
        # Keep the higher score so the surviving row is the one a human would
        # have picked anyway. Either way the survivor carries the keys of
        # everything folded into it, so a wrong collapse stays reviewable.
        if (candidate.score or 0) > (match.score or 0):
            index = kept.index(match)
            candidate.duplicate_keys = tuple(dict.fromkeys(
                match.duplicate_keys + candidate.duplicate_keys + (match.posting.key,)
            ))
            kept[index] = candidate
            dropped.append(Duplicate(candidate=match, kept_key=posting.key))
        else:
            match.duplicate_keys = tuple(dict.fromkeys(
                match.duplicate_keys + candidate.duplicate_keys + (posting.key,)
            ))
            dropped.append(Duplicate(candidate=candidate, kept_key=match.posting.key))
    return kept, dropped


# ── Attribution gate ────────────────────────────────────────────────


@dataclass(frozen=True)
class Ledger:
    """Which career claims may be attributed to which employer.

    Built from the `scoring.evidence` block in radar.config.yml. An empty
    ledger means the gate is off; `enabled` is how callers tell the difference
    between "no ledger configured" and "a ledger that forbids everything".
    """

    claims: tuple[str, ...] = ()
    employers: dict[str, frozenset[str]] = None  # name -> allowed claim names
    aliases: dict[str, str] = None  # lowercased alias -> employer name

    def __post_init__(self):
        object.__setattr__(self, "employers", self.employers or {})
        object.__setattr__(self, "aliases", self.aliases or {})

    @property
    def enabled(self) -> bool:
        return bool(self.employers)

    def resolve(self, employer: str) -> str | None:
        """Map any surface form of an employer to its ledger name.

        Falls back to scanning for aliases inside the string, because a model
        writes joined forms like "Globex/Globex Worldwide" that no exact key
        will match.
        A string naming two different employers stays unresolved: one
        declaration has to mean one employer, and guessing which half was meant
        is how an attribution slips through.
        """
        text = (employer or "").strip().lower()
        if text in self.aliases:
            return self.aliases[text]
        found = {name for alias, name in self.aliases.items()
                 if _mention_pattern(alias).search(text)}
        return found.pop() if len(found) == 1 else None

    def allows(self, employer: str, claim: str) -> bool:
        name = self.resolve(employer)
        if name is None:
            return False
        return claim in self.employers[name]


def _split_list(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in str(value or "").split("|") if part.strip())


def load_ledger(evidence: dict | None) -> Ledger:
    """Build a Ledger from the parsed `scoring.evidence` config block.

    A missing or malformed block yields a disabled ledger, which leaves model
    scoring exactly as it was before this gate existed. That is deliberate: the
    gate is opt-in, and a config typo should not silently reject every
    rationale a run produces.
    """
    if not isinstance(evidence, dict):
        return Ledger()

    claims: list[str] = []
    for entry in evidence.get("claims") or ():
        if isinstance(entry, dict) and entry.get("name"):
            claims.append(str(entry["name"]).strip())

    employers: dict[str, frozenset[str]] = {}
    aliases: dict[str, str] = {}
    for entry in evidence.get("employers") or ():
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name", "")).strip()
        if not name:
            continue
        employers[name] = frozenset(_split_list(entry.get("claims", "")))
        aliases[name.lower()] = name
        for alias in _split_list(entry.get("aliases", "")):
            aliases[alias.lower()] = name

    # A claim name outside the vocabulary is a typo in the config, and silently
    # honouring it would license an attribution nobody reviewed.
    known = set(claims)
    employers = {name: frozenset(c for c in allowed if c in known)
                 for name, allowed in employers.items()}
    return Ledger(claims=tuple(claims), employers=employers, aliases=aliases)


@dataclass(frozen=True)
class AttributionResult:
    """Verdict on one scoring response's career claims."""

    ok: bool
    violations: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.ok


def _mention_pattern(alias: str) -> re.Pattern[str]:
    # Aliases contain dots ("g.l.o.b.e.x.") and spacing varies in the wild, so
    # match the escaped alias with flexible separators rather than \b.
    parts = [re.escape(part) for part in alias.split()]
    return re.compile(r"(?<![a-z0-9])" + r"[\s./-]*".join(parts) + r"(?![a-z0-9])", re.I)


def mentioned_employers(text: str, ledger: Ledger) -> set[str]:
    """Ledger employers named anywhere in the rationale prose."""
    found = set()
    for alias, name in ledger.aliases.items():
        if _mention_pattern(alias).search(text or ""):
            found.add(name)
    return found


def validate_attribution(
    evidence: Sequence[dict],
    rationale: Sequence[str],
    ledger: Ledger,
    *,
    subject_company: str = "",
) -> AttributionResult:
    """Check a scoring response's career claims against the ledger.

    `evidence` is the structured half of the model contract: a list of
    `{"employer": ..., "claim": ...}` pairs the model must emit for every
    career claim its prose makes. Validating those pairs is exact, where
    parsing the same assertion back out of a sentence is not — a wrong
    attribution arrives as fluent, well-formed English, indistinguishable by
    shape from a correct one.

    Two rules, and both have to hold:

    - every declared pair must be allowed by the ledger, and
    - every ledger employer the prose names must appear in the declarations.

    The second rule stops the model routing around the first by praising an
    employer in prose and declaring nothing. The company being scored is
    exempt: naming it is the subject of the sentence, not a career claim.
    """
    violations: list[str] = []
    declared: set[str] = set()

    for item in evidence or ():
        if not isinstance(item, dict):
            violations.append(f"malformed evidence entry: {item!r}")
            continue
        employer = str(item.get("employer", "")).strip()
        claim = str(item.get("claim", "")).strip()
        name = ledger.resolve(employer)
        if name is None:
            violations.append(f"unknown employer: {employer!r}")
            continue
        declared.add(name)
        if claim not in ledger.claims:
            violations.append(f"unknown claim: {claim!r} for {name}")
        elif not ledger.allows(employer, claim):
            violations.append(f"unsupported: {claim} attributed to {name}")

    subject = ledger.resolve(subject_company)
    prose = " ".join(rationale or ())
    for name in sorted(mentioned_employers(prose, ledger)):
        if name == subject or name in declared:
            continue
        violations.append(f"undeclared employer named in rationale: {name}")

    return AttributionResult(ok=not violations, violations=tuple(violations))


# ── Evidence-omission check (advisory) ──────────────────────────────

# Only flat denials belong here. "Limited direct proof of X" and "lacks
# explicit 8+ years of X" are correctly-stated gaps — a rationale naming a real
# gap well is doing its job — while "no documented X" asserts the evidence does
# not exist. Treating the two alike fails the good rationales along with the
# bad ones, which is why this is advisory and not a rejection.
_FLAT_DENIAL = re.compile(
    r"\bno\s+(documented|direct\s+evidence|evidence|proof|record)\b"
    r"|\bnothing\s+documented\b"
    r"|\bno\s+\w+\s+(?:tie|ties)\s+to\b",
    re.I,
)

# Surface forms for the claim vocabulary. Only claims listed here can be
# detected in prose; a custom claim name simply never raises a flag.
_CLAIM_TERMS = {
    "ai_ml": r"\b(ai|a\.i\.|ml|machine learning|genai|gen ai|generative ai|llm|nlp|model integration)\b",
    "platform": r"\b(platform|infrastructure|developer tooling)\b",
    "data_platform": r"\b(data platform|metadata|query system|data foundation)\b",
    "people_leadership": r"\b(managing|direct reports|hiring|leveling)\b",
    "ux_research": r"\b(ux|usability|user research)\b",
    "growth_lifecycle": r"\b(activation|adoption|retention|monetization|lifecycle)\b",
    "fintech": r"\b(fintech|payments|banking)\b",
}

_SENTENCE = re.compile(r"[^.;]+[.;]?")


def omission_flags(
    rationale: Sequence[str], ledger: Ledger, *, subject_title: str = "",
) -> tuple[str, ...]:
    """Advisory: rationale sentences that deny evidence the ledger holds.

    Not a rejection. Whether a denial is wrong or is a fair statement about
    this posting's specific bar is a judgment call, so it goes to the human
    reading the briefing rather than silently rerolling a response that may
    well be right.
    """
    covered = {claim for allowed in ledger.employers.values() for claim in allowed}
    flags: list[str] = []
    for sentence in _SENTENCE.findall(" ".join(rationale or ())):
        if not _FLAT_DENIAL.search(sentence):
            continue
        # The posting's own title is not a claim about the candidate. Without
        # this, "...core requirements for a Platform Product Manager" reads as
        # denying platform evidence, when the phrase that matched is the job's
        # own name. Segments, not the whole title: a rationale cites "a
        # Platform Product Manager", never the full listed title.
        haystack = sentence
        for segment in (subject_title or "").split(","):
            segment = segment.strip()
            if len(segment.split()) >= 2:
                haystack = re.sub(re.escape(segment), " ", haystack, flags=re.I)
        for claim in sorted(covered):
            pattern = _CLAIM_TERMS.get(claim)
            if pattern and re.search(pattern, haystack, re.I):
                flags.append(f"denies documented {claim} evidence: {sentence.strip()}")
                break
    return tuple(flags)
