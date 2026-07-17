# Agent Instructions

**Read this file completely before taking action in this repository.**

This repository is a Markdown-based job search operating system maintained by a human and their AI agents together.

## Repository Model

- `Companies/` contains one file per company — the **source of truth** for everything about that company.
- `PIPELINE.md` is a single-table live status board generated from the company files.
- `GOALS.md` defines target roles, positioning, and priority rules.
- `Interview Prep/` holds cross-company prep: the story bank and interviewer questions.
- `Resumes/` tracks the baseline resume and per-company tailored versions.
- `tools/` contains optional local tooling. Tools read the Markdown and write only their own documented build artifacts.

## Core Principle

Everything about a company lives in one file: role details, contacts, full conversation history, follow-ups, and resume notes. Keep it co-located and scannable. Do not scatter company facts across other files — `PIPELINE.md` is a view, never a second source of truth.

## Company File Template

```markdown
---
company: [Name]
stage: [Seed | Series A | Series B | Series C | Public | Private]
size: [headcount]
status: [prospect | outreach | applied | screen | interview | offer | paused | rejected | withdrawn | closed]
role: [Job title]
priority: [P0 | P1 | P2 | P3]
source: [job board | referral | recruiter outreach | inbound | etc.]
recruiter: [Name]
last_contact: [YYYY-MM-DD]
next_action: [One-line description of what to do next]
next_action_date: [YYYY-MM-DD]
resume_ref: [Link or path to the tailored resume]
---

# [Company] — [Role]

## Company Overview
[What they do, product, market position, stage notes]

## Role Details
[Scope, team, reporting structure, key responsibilities, comp range if known]

## Contacts

| Name | Title | Profile | Notes |
|------|-------|---------|-------|
| | | | |

## Conversation Log

### [YYYY-MM-DD] — [Recruiter Screen | Phone | Technical | Hiring Manager | Offer | Email] — [Contact Name]

**Topics covered:**
-

**Their signals:**
-

**My signals:**
-

**Follow-ups:**
- [ ] [Action — owner — due date]

---

## Resume Notes
[Key themes, differentiators, keywords, and angles to emphasize for this role]

## Status Log
- YYYY-MM-DD: [Status change or notable event]
```

## Conversation Logging

When the user shares notes from a call, email, or interview:

1. Append a new `### [date] — [type] — [contact]` block to the company's Conversation Log.
2. Extract every follow-up action as a `- [ ]` checkbox with an owner and due date.
3. Update the `last_contact`, `next_action`, and `next_action_date` frontmatter fields.
4. Add a Status Log entry if the status changed.
5. Regenerate `PIPELINE.md` with:
   ```bash
   python3 tools/job_search_os.py pipeline --write
   ```

## PIPELINE.md Maintenance

`PIPELINE.md` is a generated single-table status board. Regenerate it whenever:

- A new company file is created.
- A company's status, last contact, next action, or due date changes.

```bash
python3 tools/job_search_os.py pipeline --write
python3 tools/job_search_os.py check
```

Status flow: `prospect` → `outreach` → `applied` → `screen` → `interview` → `offer`, with `paused` for tracks intentionally on hold.

**Closing a track:** when a company rejects, ghosts, or the user withdraws, set the company file's status (`rejected` / `withdrawn` / `closed`), add a Status Log entry with the outcome, and **move the row from the live table to the `## Closed` section**. The live table only ever contains open work — the pipeline dashboard treats every live row as an active track.

## Follow-Up Tracking

When asked "what are my job search follow-ups?" or similar:

1. Scan all `Companies/*.md` files for open `- [ ]` checkboxes in Conversation Log sections.
2. Check every `next_action_date` against today.
3. Group by company, show due date and owner, and flag anything overdue.
4. Flag tracks whose `last_contact` is more than 14 days old with no scheduled next step.

Preferred command:

```bash
python3 tools/job_search_os.py report --write
```

## Priority Guidelines

- **P0** — Active interview process or offer pending; action needed this week.
- **P1** — Screen scheduled or completed; follow-up required this month.
- **P2** — Warm lead, application submitted, or active outreach.
- **P3** — Speculative, paused, or early research; no response yet.

## Resume Tailoring

Keep one baseline resume. For each application, create a manifest first:

```bash
python3 tools/job_search_os.py resume-manifest --company "[Company]" --write
```

Then fork the resume document, apply the manifest edits, and record the link in the company file's `resume_ref` frontmatter. See `Resumes/README.md`.

## Application Drafting

Application drafts are review-only:

```bash
python3 tools/job_search_os.py application-draft --company "[Company]" --write
```

Never submit a form, send an email, or contact anyone automatically.

## Safety

- Never expose recruiter contact details, compensation data, or interview specifics outside this repository.
- Never send outreach messages, submit applications, or contact anyone on the user's behalf without explicit confirmation.
- Ask before any destructive action or bulk rewrite affecting more than five files.
- This template is public; a personalized instance must be private.
