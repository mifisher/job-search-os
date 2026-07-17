# Job Search OS

A Markdown-based operating system for running a job search — designed for both humans and AI agents.

A serious job search is a pipeline-management problem: a dozen or more companies at different stages, each with its own recruiter, conversation history, follow-up clock, tailored resume, and next action. Most of that state lives in scattered emails, browser tabs, and memory — which is exactly where it gets dropped. Job Search OS keeps all of it in plain Markdown files that you can read in any editor, browse as an Obsidian vault, and hand to any AI agent as a shared source of truth.

This repository is a public starter template. **It contains only fictional placeholder content.** A real job search involves recruiter names, compensation data, and interview details — keep your copy in a **private** repository.

## How It Works

Three ideas carry the whole system:

1. **One file per company is the source of truth.** Everything about a company lives in `Companies/[Company].md`: role details, contacts, the full conversation log, follow-ups, resume notes, and a status history. Nothing about a company is stored anywhere else — so neither you nor an agent ever has to reconcile conflicting copies.
2. **The pipeline is a status board, not a database.** `PIPELINE.md` is a single Markdown table with one row per active track: status, last contact, next action, due date. Closed tracks move to a `## Closed` section so the live table only ever shows open work. It is glanceable in any editor and trivially parseable by tools.
3. **Agents follow written protocols.** `AGENTS.md` tells any AI agent how to log a conversation, update the pipeline, surface overdue follow-ups, and close out a track — so every agent session leaves the system more organized, not less.

## Automation Layer

The repository includes a dependency-free automation layer that keeps the Markdown system auditable:

```bash
python3 tools/job_search_os.py check
python3 tools/job_search_os.py pipeline --write
python3 tools/job_search_os.py report --write
python3 tools/job_search_os.py resume-manifest --company "Acme Robotics" --write
python3 tools/job_search_os.py application-draft --company "Acme Robotics" --write
```

It adds the CareerOps-inspired capabilities this template is meant to demonstrate:

- opportunity scoring with a visible 10-dimension rubric;
- pipeline generation from company frontmatter;
- duplicate, metadata, and pipeline-drift checks;
- optional posting URL liveness checks;
- follow-up and open-loop reporting;
- funnel analytics by status and source;
- ATS/posting scan ranking without submitting applications;
- resume edit manifests that preserve your preferred external document renderer;
- review-only application drafts grounded in the story bank.

The generated `job-search-os-report.md`, resume manifests, and application drafts are safe sample artifacts when run against the fictional data in this public template.

## The Pipeline Dashboard

The repository ships with a visual dashboard that renders `PIPELINE.md` as a Kanban board in your browser:

```bash
python3 tools/pipeline_board.py --open
```

- **Columns by stage:** Prospect → Outreach → Applied → Screen → Interview → Offer, plus Paused.
- **Company radar:** one health card per company (At Risk / Active / Waiting / Clear, open roles, nearest due date). Click to filter the board to that company.
- **Cards** show the role, a priority badge derived from stage, due dates with overdue and due-soon highlighting, a stale flag when a track has gone quiet too long, and the next action — with the card title deep-linking to the company file in Obsidian.
- **Filters:** priority chips and live search, combinable with the company filter.

The board is read-only by design: the Markdown stays the single source of truth, and the generated `tools/dashboard.html` is a gitignored build artifact. The script is dependency-free Python 3 and the HTML is fully self-contained (no network requests), so it works on a fresh clone with zero setup. Run the tests with `python3 -m unittest tools.tests.test_pipeline_board`.

## Getting Started

1. Click **Use this template** on GitHub and create a new **private** repository.
2. Clone it and open the folder in your editor (or as an Obsidian vault).
3. Replace the fictional example in `Companies/` with your first real company file, using the template in `AGENTS.md`.
4. Update `PIPELINE.md` so the table reflects your actual tracks.
5. Personalize `GOALS.md` with your target roles, positioning, and priority rules.
6. Point your AI agent at the repo and say:

   > Read AGENTS.md completely, then look at PIPELINE.md and tell me my most urgent follow-ups.

## Directory Structure

```text
job-search-os/
├── AGENTS.md              # Agent protocols: logging, pipeline upkeep, follow-ups
├── GOALS.md               # Target roles, positioning, and priority rules
├── PIPELINE.md            # Live status board — every active track at a glance
├── Companies/             # One file per company: the source of truth
├── Interview Prep/        # Story bank and question prep that work across companies
├── Resumes/               # Baseline + tailored resume tracking
└── tools/
    ├── job_search_os.py   # Checks, scoring, generated pipeline, reports, draft manifests
    └── pipeline_board.py  # Generates the visual pipeline dashboard
```

## Core Workflows

### Log a conversation

After any call, email, or interview, tell your agent what happened. It appends a dated entry to the company's Conversation Log, extracts follow-ups as checkboxes with owners and due dates, updates the frontmatter (`last_contact`, `next_action`, `next_action_date`), and refreshes the generated `PIPELINE.md`.

### Surface follow-ups

Ask "what are my job search follow-ups?" The agent scans every company file for open checkboxes and overdue `next_action_date`s, groups them by company, and flags anything that has gone quiet. `python3 tools/job_search_os.py report --write` creates the same view as Markdown.

### Tailor a resume

Keep one baseline resume and fork a copy per company. `python3 tools/job_search_os.py resume-manifest --company "Acme Robotics" --write` creates a reviewable edit manifest before you touch the final resume document. `Resumes/README.md` describes the naming convention and how the tailored version is linked from the company file's `resume_ref` frontmatter.

### Close out a track

When a company rejects, ghosts, or you withdraw: set the company file's status, add a Status Log entry with the outcome, and move the pipeline row to the `## Closed` section. History is preserved; the live board stays clean.

## Design Principles

- Markdown is the database. Everything is portable, diffable, and human-readable.
- One canonical location per fact. Company files own company facts; the pipeline is a view.
- Agents operate under written protocols, not improvisation.
- Follow-up discipline is the whole game — the system exists to make dropped loops visible.
- Dashboards are generated artifacts, never sources of truth.
- Private data belongs only in a private instance.
- Drafts are review-only. The tooling never sends messages or submits applications.

## Related

Job Search OS is a companion to [Personal OS](https://github.com/mifisher/personal-os), a general-purpose Markdown knowledge system for humans and AI agents. They share the same philosophy: shared context, durable memory, and auditable workflows. Run them separately or drop this structure into a Personal OS vault as a subsystem.

## License

This work is licensed under [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-nc-sa/4.0/).

You may share and adapt it with attribution for noncommercial purposes. Adaptations must use the same license.

Copyright © 2026 [Your Name].
