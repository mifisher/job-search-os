# Resumes

One baseline resume, forked per application. Never edit the baseline for a specific company.

## Workflow

1. Maintain a single **baseline resume** - the honest, current, general-purpose version.
2. Generate a manifest before editing: `python3 tools/job_search_os.py resume-manifest --company "Acme Robotics" --write`.
3. For each application, **fork a copy** named `[company]-[role].md` or link to wherever the document lives, such as Google Docs, PDF, or another document tool.
4. Tailor it using the company file's **Resume Notes** section: mirror the job description's language, reorder bullets for relevance, cut what doesn't serve this role.
5. Record the tailored version in the company file's `resume_ref` frontmatter. Every application should trace to exactly the resume it used.

## Why the indirection

When a recruiter calls three weeks after you applied, you want to see precisely what they're looking at. The `resume_ref` link makes that a one-click lookup instead of an archaeology dig through your downloads folder.

## Tracking

This directory can hold the tailored files directly, or just an index of links if your resumes live in a docs tool. Either way, the company file's `resume_ref` is the canonical pointer.
