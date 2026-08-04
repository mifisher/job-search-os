# Resumes

Baseline resumes, forked per application. Never edit a baseline for a specific company.

## Optional Generate Resume skill

The public [Generate Resume skill](https://github.com/mifisher/generate-resume) turns a Job Search OS resume manifest into an evidence-backed, role-specific resume fork. It adds three safeguards around the document step: every material claim must trace to candidate-approved evidence, the candidate reviews the proposed changes before a document is created, and page count or formatting is verified from the rendered output when tools permit.

The two projects remain independent:

- Job Search OS owns discovery, the company record, the pipeline, and the initial edit manifest.
- Generate Resume owns requirement-to-evidence mapping, candidate approval, document creation, and rendered-output verification.
- The final resume link or path returns to the company file's `resume_ref`; `PIPELINE.md` remains a generated view.

Suggested agent prompt:

```text
Read AGENTS.md, GOALS.md, Companies/<Company>.md, and the generated resume manifest. Then use $generate-resume with my private baseline and evidence bank. Show me the change manifest before creating a document. After I approve and the output is verified, update resume_ref and regenerate PIPELINE.md.
```

Keep real resumes, evidence banks, recruiter information, and tailored variants in your private instance. Neither project submits applications.

## Workflow

1. Maintain one or more **baseline resumes** — honest, current, general-purpose. Register each under [Active Versions](#active-versions) below.
2. Generate a manifest before editing: `python3 tools/job_search_os.py resume-manifest --company "Acme Robotics" --write`.
3. For each application, **fork a copy** — by hand, or with `resume-fork` if your baselines live in Google Docs.
4. Tailor it using the company file's **Resume Notes** section: mirror the job description's language, reorder bullets for relevance, cut what doesn't serve this role.
5. Record the tailored version in the company file's `resume_ref` frontmatter. Every application should trace to exactly the resume it used.

## Why the indirection

When a recruiter calls three weeks after you applied, you want to see precisely what they're looking at. The `resume_ref` link makes that a one-click lookup instead of an archaeology dig through your downloads folder.

## Active Versions

Register each baseline here. `tools/resume_fork.py` reads the document IDs from this
section and deliberately does not cache them in code — a stale ID silently forks the
wrong document.

Each role family in `radar.config.yml` names a `resume_baseline` letter, so a role
promoted by Radar already knows which baseline to fork.

### A. Specialist track

**Doc:** `https://docs.google.com/document/d/YOUR_SPECIALIST_DOC_ID/edit`
**Use for:** roles matching the first family in `radar.config.yml` — by default the
AI-deployment / forward-deployed track.

### B. Generalist track

**Doc:** `https://docs.google.com/document/d/YOUR_GENERALIST_DOC_ID/edit`
**Use for:** everything else — the default for most product roles.

## Forking with the Google Docs API

If your baselines live in Google Docs, `tools/resume_fork.py` forks them without a browser:

```bash
python3 tools/job_search_os.py resume-fork --spec "Resumes/Fork Specs/acme.json" --dry-run
python3 tools/job_search_os.py resume-fork --spec "Resumes/Fork Specs/acme.json" --write
```

A spec is JSON: `baseline` (`"A"` or `"B"`), `company`, `role`, `month`, and an ordered
list of `{find, replace}` pairs. Each `find` must be copied exactly from the baseline
and must occur exactly once. See `Resumes/Fork Specs/example.json`.

**Why this preserves formatting.** Building a resume from HTML or Markdown *converts*
the document and discards margins, fonts, tab-stop dates, and justification — content
reflows and spills to a second page. This script does something different: it copies
the baseline, which inherits every style, then swaps characters inside existing text
runs using the Docs API `replaceAllText`. That is the same operation the Docs UI's
Find & Replace performs, so inserted text takes the style of the run it lands in.

**Why it beats doing it by hand in a browser.** `replaceAllText` returns
`occurrencesChanged`. A replacement that silently matches nothing returns `0` and the
script aborts, naming the document. The Docs UI cannot report that, and a silent no-op
is exactly how a hand-driven session corrupts a line without anyone noticing.

Guards, each covered by a test:

- `--dry-run` validates every find-string against the live baseline **before** copying, so a typo costs nothing instead of leaving a junk document in Drive.
- A find-string matching zero or two-plus times is rejected up front — a double match would rewrite a line nobody meant to touch.
- Duplicate find-strings in one spec are rejected; the second would always report `0` and abort a fork that was fine.
- The result is exported to PDF and checked for page count, because the Docs API does not expose it.

Two constraints carry over from the UI:

- **Keep each find-string inside a single uniform run** — a bullet body, a summary sentence. A match spanning differently-styled runs collapses to the first run's style.
- **Avoid edits needing new paragraphs.** `replaceAllText` cannot add newlines cleanly. Fold new content into existing sentences instead.

### Credentials

One-time setup, stored outside the repository so nothing is ever committed:

1. Create a Google Cloud project and enable the **Google Docs API** and **Google Drive API**.
2. Create an OAuth client of type **Desktop app** and download the JSON.
3. Save it as `~/.config/job-search-os/client_secret.json`.

The first `--write` opens a browser once for consent and caches a refresh token at
`~/.config/job-search-os/gdocs-token.json`. Scopes: `documents` to edit, and `drive` to
copy the baseline — `drive.file` is not enough, as it only covers files the app itself
created.

If the script cannot authenticate it says so and exits non-zero. Fork by hand rather
than falling back to HTML conversion.

## Tracking

This directory can hold tailored files directly, or just an index of links if your
resumes live in a docs tool. Either way, the company file's `resume_ref` is the
canonical pointer.
