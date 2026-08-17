#!/usr/bin/env python3
"""Interactive first-run setup for Job Search OS.

Asks what you're looking for, where you can work, and which companies to
watch, then writes `radar.config.yml`, seeds `GOALS.md`, and clears out the
fictional example data.

    python3 setup.py

Nothing is written until you confirm at the end, and an existing config is
never overwritten without asking. Re-running it is safe.

Standard library only, like the rest of this repository.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "radar.config.yml"
GOALS = ROOT / "GOALS.md"
COMPANIES = ROOT / "Companies"
PIPELINE = ROOT / "PIPELINE.md"

# Companies shipped as examples. Removing these is the point of a fresh start.
EXAMPLE_COMPANIES = {
    "Acme Robotics.md", "Contoso Health.md", "Globex.md",
    "Initech.md", "Northwind Analytics.md", "Umbrella Corp.md",
}

# Ready-made role families. Picking one beats staring at an empty regex.
ROLE_PRESETS = {
    "1": ("Product management", "product", "B", [
        "principal product manager", "staff product manager", "senior product manager",
        "group product manager", "lead product manager", "director of product",
        "director, product", "head of product", "vp product", "product manager",
    ], [], []),
    "2": ("AI deployment / forward-deployed", "ai_deployment", "A", [
        "forward deployed", "forward-deployed", "deployment lead", "deployment manager",
        "deployment engineer", "deployment architect", "deployment strategist",
        "ai deployment", "applied ai",
    ], [
        "solutions architect", "solutions engineer", "implementation manager",
        "implementation consultant", "transformation lead", "adoption lead",
        "enablement lead",
    ], ["ai", "genai", "generative ai", "agent", "agentic", "llm"]),
    "3": ("Engineering", "engineering", "B", [
        "staff software engineer", "principal engineer", "senior software engineer",
        "engineering manager", "director of engineering", "software engineer",
    ], [], []),
    "4": ("Design", "design", "B", [
        "principal designer", "staff designer", "senior product designer",
        "design manager", "head of design", "product designer",
    ], [], []),
    "5": ("Data / ML", "data", "B", [
        "staff data scientist", "senior data scientist", "machine learning engineer",
        "principal data scientist", "head of data", "data scientist",
    ], [], []),
}

DEFAULT_EXCLUDES = [
    "intern", "internship", "new grad", "university",
    "apprentice", "working student", "part-time",
]

DEFAULT_MODELS = [
    "nvidia/nemotron-3-super-120b-a12b:free",
    "openai/gpt-oss-20b:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
]

# Placeholders, not suggestions. A starter list of real employers is somebody
# else's target list, and the failure mode is quiet: it scans boards you never
# chose and fills your briefing with roles you did not ask for. These slugs
# resolve to nothing, so `radar verify` fails loudly until you replace them.
STARTER_BOARDS = [
    ("Acme Robotics", "greenhouse", "acmerobotics"),
    ("Globex", "ashby", "globex"),
    ("Initech", "lever", "initech"),
    ("Northwind Analytics", "greenhouse", "northwindanalytics"),
    ("Contoso Health", "ashby", "contosohealth"),
]


# ── prompting ───────────────────────────────────────────────────────


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nSetup cancelled. Nothing was written.")
        sys.exit(1)
    return answer or default


def ask_list(prompt: str, default: list[str] | None = None) -> list[str]:
    default = default or []
    hint = ", ".join(default)
    answer = ask(f"{prompt}\n  (comma-separated)", hint)
    return [part.strip() for part in answer.split(",") if part.strip()]


def ask_yes(prompt: str, default: bool = True) -> bool:
    answer = ask(f"{prompt} (y/n)", "y" if default else "n").lower()
    return answer.startswith("y")


def heading(text: str) -> None:
    print(f"\n\033[1m{text}\033[0m")
    print("─" * max(12, len(text)))


# ── config rendering ────────────────────────────────────────────────


def render_config(answers: dict) -> str:
    def block(items, indent="    "):
        return "\n".join(f"{indent}- {item}" for item in items) if items else f"{indent}# none"

    families = []
    for family in answers["families"]:
        label, name, baseline, titles, guarded, context = family
        chunk = [
            f"  - name: {name}",
            f"    resume_baseline: {baseline}",
            "    titles:",
            block(titles, "      "),
        ]
        if guarded:
            chunk += ["    guarded_titles:", block(guarded, "      "),
                      "    requires_context:", block(context, "      ")]
        families.append("\n".join(chunk))

    companies = "\n".join(
        f"  - {{name: {n}, ats: {a}, slug: {s}, enabled: true}}"
        for n, a, s in answers["companies"]) or "  # add companies here"

    return f"""# Radar configuration — generated by setup.py on first run.
#
# Radar is the inbound half of Job Search OS: it scans public ATS job boards,
# filters to roles you'd want, scores them, and writes a ranked review record
# you triage with checkboxes.
#
# Everything personal lives here. Re-run `python3 setup.py` any time, or edit
# this file directly — the code reads it and hardcodes nothing.

# Where you can work without sponsorship. Roles outside this are still
# surfaced, but scored lower and flagged, so you see them without being misled
# about how reachable they are.
work_authorization:
{block(answers["work_authorization"], "  ")}

# Radar scores location on a 0-10 tier. This ordering is remote-first: a remote
# role you can legally take outranks an on-site role in your home city.
locations:

  # Tier 10 — remote, scoped somewhere you can work.
  remote_scope:
{block(answers["remote_scope"], "    ")}

  # Tier 8 — your home metro, on-site or hybrid. No relocation.
  home_metro:
{block(answers["home_metro"], "    ")}

  # Tier 6 — other metros you would relocate to domestically.
  relocation_metros:
{block(answers["relocation_metros"], "    ")}

  # Tier 4 (remote) / Tier 3 (on-site) — places you'd consider but cannot work
  # in without sponsorship. "Canada (Remote)" means remote *within* Canada and
  # still needs local work rights, which is why it ranks below a domestic
  # on-site role rather than as remote.
  international:
{block(answers["international"], "    ")}

# Role families map matching titles to a resume baseline, so a promoted role
# already knows which resume to fork. First match wins — put the more specific
# family first.
#
# `requires_context` guards broad titles: the title must ALSO contain one of
# those terms. Without it, "Implementation Manager" matches every generic
# change-management role and floods the queue.
role_families:
{chr(10).join(families)}

# Rejected before any family match.
exclude_titles:
{block(answers["exclude_titles"], "  ")}

# Radar always produces a deterministic keyword score. Set OPENROUTER_API_KEY
# and it also scores each new role with a model against the same 10 rubric
# dimensions, with a short rationale. If every model fails, the deterministic
# score stands and the record says so.
scoring:
  models:
{block(answers["models"], "    ")}
  # Files describing your background, sent as context. Repo-relative.
  context_files:
{block(answers["context_files"], "    ")}
  # Cap on model calls per run. Free tiers are rate limited; the rest keep
  # their deterministic score and still appear in the record.
  limit: {answers["limit"]}
  # Wall-clock ceiling in seconds. Free-model latency is not something you
  # control, and the failure mode is slowness rather than errors.
  time_budget: 900

# The boards Radar scans. Every entry is a public, unauthenticated endpoint.
#
# Find the slug in the careers URL:
#   job-boards.greenhouse.io/SLUG    -> ats: greenhouse
#   jobs.ashbyhq.com/SLUG            -> ats: ashby
#   jobs.lever.co/SLUG               -> ats: lever
#   SLUG.wdN.myworkdayjobs.com/SITE  -> ats: workday, pod: wdN, site: SITE
#
# Verify before trusting: a wrong slug returns nothing and looks exactly like
# a company with no open roles.
#   python3 tools/job_search_os.py radar verify
companies:
{companies}
"""


def render_goals(answers: dict) -> str:
    families = ", ".join(f[0] for f in answers["families"])
    locations = ", ".join(
        answers["remote_scope"][:1] + answers["home_metro"] + answers["relocation_metros"])
    return f"""# Goals

## What I'm looking for

**Target roles:** {families}

**Locations:** {locations or "add your target locations"}

**Work authorization:** {", ".join(answers["work_authorization"])}

## Positioning

_What you want to be known for. Two or three sentences. Radar sends this to the
scoring model as context, so be concrete about the work you've actually done._

## Priority rules

- **P0** — Active interview process or offer pending; action needed this week.
- **P1** — Recruiter screen scheduled or completed; follow up this month.
- **P2** — Application submitted, or a warm lead worth keeping warm.
- **P3** — Speculative or early outreach, no response yet.

## What I'm not looking for

_Being explicit here is what keeps the funnel honest. Roles you would decline
should not be occupying review time._
"""


# ── steps ───────────────────────────────────────────────────────────


def collect_answers() -> dict:
    print("\n\033[1mJob Search OS — setup\033[0m")
    print("Answers become radar.config.yml. Press Enter to accept a default.\n"
          "Nothing is written until you confirm at the end.")

    heading("1. What are you looking for?")
    for key, (label, *_ ) in ROLE_PRESETS.items():
        print(f"  {key}. {label}")
    picked = ask("Pick one or more (e.g. 1 or 2,1 — the first is checked first)", "1")
    keys = [k.strip() for k in picked.split(",") if k.strip() in ROLE_PRESETS]
    if not keys:
        keys = ["1"]
    families = [ROLE_PRESETS[k] for k in keys]
    print(f"  → {', '.join(f[0] for f in families)}")

    heading("2. Where can you work?")
    print("The country or countries where you don't need sponsorship.")
    work_auth = ask_list("Work authorization", ["United States"])
    remote_scope = ask_list(
        "Keywords that mark a remote role you could take\n"
        "  (matched next to the word 'remote' in a posting's location)",
        ["US", "U.S.", "USA", "United States"])
    home_metro = ask_list("Your home metro — on-site here needs no relocation", [])
    relocation = ask_list("Other metros you'd relocate to", [])
    international = ask_list(
        "Places you'd consider but can't work in without sponsorship\n"
        "  (surfaced and flagged, never filtered out)", [])

    heading("3. What should never appear?")
    excludes = ask_list("Title words to reject outright", DEFAULT_EXCLUDES)

    heading("4. Which companies should Radar watch?")
    print("Public job boards. You can add more later by editing the config.")
    companies = list(STARTER_BOARDS) if ask_yes(
        f"Start with {len(STARTER_BOARDS)} well-known boards ({', '.join(n for n, _, _ in STARTER_BOARDS[:3])}…)?"
    ) else []
    while ask_yes("Add another company?", default=not companies):
        name = ask("  Company name")
        if not name:
            break
        ats = ask("  ATS (greenhouse / ashby / lever / workday)", "greenhouse").lower()
        slug = ask("  Slug from the careers URL")
        if name and slug and ats in {"greenhouse", "ashby", "lever", "workday"}:
            companies.append((name, ats, slug))
            print(f"  → added {name}")
        else:
            print("  → skipped (need a name, a valid ATS, and a slug)")

    heading("5. Scoring (optional)")
    print("With an OPENROUTER_API_KEY, Radar adds model reasoning per role.")
    print("Without one it still scores deterministically — the free models below")
    print("are a starting point, not a requirement.")
    context_files = ask_list(
        "Files describing your background, for scoring context",
        ["Resumes/README.md", "Interview Prep/story-bank.md"])
    limit = ask("Max model calls per run", "40")

    return {
        "families": families,
        "work_authorization": work_auth,
        "remote_scope": remote_scope,
        "home_metro": home_metro,
        "relocation_metros": relocation,
        "international": international,
        "exclude_titles": excludes,
        "companies": companies,
        "models": DEFAULT_MODELS,
        "context_files": context_files,
        "limit": limit if limit.isdigit() else "40",
    }


def clear_examples() -> list[str]:
    """Remove the fictional company files and reset the pipeline table."""
    removed = []
    for name in EXAMPLE_COMPANIES:
        path = COMPANIES / name
        if path.exists():
            path.unlink()
            removed.append(name)
    if PIPELINE.exists():
        text = PIPELINE.read_text(encoding="utf-8")
        # Keep the header rows, drop the example data rows.
        lines = [ln for ln in text.splitlines()
                 if not re.match(r"^\|\s*\[", ln)]
        PIPELINE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return removed


def main() -> int:
    if not CONFIG.parent.exists():
        print("Run this from inside the repository.")
        return 1

    answers = collect_answers()

    heading("Review")
    print(f"  Role families      {', '.join(f[0] for f in answers['families'])}")
    print(f"  Work authorization {', '.join(answers['work_authorization']) or '(none)'}")
    print(f"  Home metro         {', '.join(answers['home_metro']) or '(none)'}")
    print(f"  Relocation         {', '.join(answers['relocation_metros']) or '(none)'}")
    print(f"  International      {', '.join(answers['international']) or '(none)'}")
    print(f"  Companies          {len(answers['companies'])}")

    print()
    if CONFIG.exists():
        print(f"  {CONFIG.name} already exists.")
        if not ask_yes(f"  Overwrite it? (a backup is kept as {CONFIG.name}.bak)", False):
            print("\nNothing written.")
            return 0
        shutil.copy2(CONFIG, CONFIG.with_suffix(".yml.bak"))

    if not ask_yes("Write the config now?"):
        print("\nNothing written.")
        return 0

    CONFIG.write_text(render_config(answers), encoding="utf-8")
    print(f"\n  wrote {CONFIG.name}")

    if not GOALS.exists() or ask_yes(f"  Overwrite {GOALS.name} with a seeded version?", False):
        GOALS.write_text(render_goals(answers), encoding="utf-8")
        print(f"  wrote {GOALS.name}")

    if ask_yes("  Delete the fictional example companies?", True):
        removed = clear_examples()
        print(f"  removed {len(removed)} example company file(s) and cleared PIPELINE.md")

    # Prove the config actually parses before claiming success.
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        from radar.config import enabled_companies, load_config
        config = load_config(ROOT)
        boards = enabled_companies(config)
    except Exception as error:  # noqa: BLE001 — surface anything to the user
        print(f"\n  The config was written but does not parse: {error}")
        print("  Edit radar.config.yml by hand, or re-run setup.")
        return 1

    print(f"  config parses: {len(config.families)} role families, {len(boards)} boards")

    heading("Next")
    print("  1. Check every board resolves (a wrong slug looks like an empty board):")
    print("       python3 tools/job_search_os.py radar verify")
    print("  2. Preview today's roles without writing anything:")
    print("       python3 tools/job_search_os.py radar collect --dry-run")
    print("  3. Write the first record, then open it and tick Promote or Dismiss:")
    print("       python3 tools/job_search_os.py radar collect --write")
    print("  4. Act on what you ticked:")
    print("       python3 tools/job_search_os.py radar process --write")
    print("\n  Optional: export OPENROUTER_API_KEY to add model reasoning per role,")
    print("  and fill in the Positioning section of GOALS.md so scoring has context.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
