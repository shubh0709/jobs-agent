# Jobs Agent

## Current product flow

This application is being kept focused on finding roles at selected companies, preparing applications, and retaining an application history.

1. Add companies manually, import a CSV/XLSX list, or edit `companies.toml`.
2. Read public job listings from supported company career systems. Add direct job links when needed.
3. Save a PDF, DOCX, or TXT resume and optional verified answer bank.
4. Tailor a resume for each role with the signed-in Codex CLI, create a searchable PDF, and fill the company application form in Chrome.
5. Submit after review or enable automatic submission for complete forms. The queue stops when required information or a confirmed receipt is missing.
6. Track roles, application attempts, resume versions, timestamps, and queue progress in the persistent local database.

## Functionality inventory

| Functionality | Status in the focused app |
|---|---|
| Company list management, CSV/XLSX import, pause/resume | Keep |
| Public career listing discovery and role search/filtering | Keep |
| Direct job links and persistent application queue | Keep |
| Per-role resume tailoring, resume versions, PDF generation | Keep |
| Chrome form preparation and optional submission | Keep |
| Durable roles, attempts, and application activity history | Keep |
| Local SQLite storage | Keep; default and persistent |
| PostgreSQL storage | Optional; not needed for a laptop-only setup |
| Google Docs/Drive answer bank | Optional; only read-only access for application answers |
| Gmail scanning, Gmail drafts, recruiter mail pipeline | Legacy workflow; not part of the focused flow |
| AWS Lambda, DynamoDB, scheduled production deployment, alarms | Legacy deployment; not part of the focused flow |
| Google Sheets synchronization | Legacy workflow; not part of the focused flow |
| Referrals, call log, Today action list, email pipeline | Legacy dashboard features; not part of the focused flow |
| Streamlit overview and MCP endpoint | Removed |

The dashboard presents **Roles**, **Tracker**, **Application activity**, **Companies**, **Resume Optimizer**, and **Settings**. Resume Optimizer accepts pasted or linked job descriptions and pasted, linked, or uploaded resumes, then creates a source-grounded PDF with measured requirement coverage. The local server exposes only the company, application, and resume-optimization API routes. Production and secondary-dashboard entry points have been removed. Some historical modules and tests remain in the repository but are not loaded by the local runtime. Existing SQLite tracking data is preserved.

## Run locally

See [run_app.md](run_app.md) for setup and usage. In short:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[local]'
test -f .env || cp .env.example .env
.venv/bin/python scripts/local.py refresh
.venv/bin/python scripts/local.py serve
```

The dashboard binds to `127.0.0.1`. SQLite records are stored in `data/jobs-agent.sqlite` and survive restarts. The Chrome application queue needs Google Chrome and a Codex CLI session (`codex login`).

## Tests

Run the focused and supporting test suite with:

```sh
.venv/bin/pytest -q
```

Some browser tests bind a local HTTP server and require localhost socket access.
