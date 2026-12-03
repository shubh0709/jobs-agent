# Run Jobs Agent locally

## First-time setup

From the project folder:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[local]'
test -f .env || cp .env.example .env
```

The default database is `data/jobs-agent.sqlite`. It is local and persistent. The app does not need AWS, Gmail, Google Sheets, or a production deployment to run.

## Start the app

Check company career listings and start the dashboard:

```sh
.venv/bin/python scripts/local.py refresh
.venv/bin/python scripts/local.py serve
```

Open the `Dashboard:` address printed in the terminal, normally `http://127.0.0.1:8765`. Keep that terminal open while using the app; press Ctrl+C to stop it.

The dashboard has four areas:

- **Companies:** add companies, import CSV/XLSX lists, and pause or resume company searches.
- **Roles:** filter discovered roles, paste direct job links, select roles, and start the Chrome application queue.
- **Application activity:** review queued jobs, attempts, status, and saved resume versions.
- **Settings:** upload a PDF/DOCX/TXT resume and optionally provide verified application answers.

Before using resume tailoring, sign in to the local Codex CLI once:

```sh
codex login
codex login status
```

The queue uses Google Chrome. Isolated Chrome stores company-site sign-ins in a separate profile. **My signed-in Chrome** uses an existing Chrome session and requires Chrome remote debugging. The queue only fills clearly identified fields; it can stop for review when questions or required values are missing. Automatic submission is opt-in.

The answer bank is optional. A local file upload needs no Google account. If you use a private Google Doc, Settings can connect read-only Google Docs/Drive access. Gmail access is not used by the application flow.

## Durable tracking

Company records, discovered roles, queue entries, application attempts, and resume versions are kept in SQLite across restarts. The database path is printed in Application activity. Back up `data/jobs-agent.sqlite` along with `data/application-resumes/` if you want an external copy.

Use **Check company websites** in the dashboard or rerun `scripts/local.py refresh` when roles need updating. Avoid frequent refreshes because career sites may rate-limit requests.
