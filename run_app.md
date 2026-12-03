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

The answer bank is optional. A local file upload needs no Google account. If you use a private Google Doc, Settings can connect read-only Google Docs/Drive access. Gmail access is not used by the application flow. Resume tailoring makes an initial LLM edit, then up to five measured refinement passes for requirements already supported by the resume or verified answers. It stops at 90% coverage, when coverage stops improving, or when the remaining requirements lack evidence. Unsupported requirements stay out of the resume and the application remains for review.

## Live Playwright application flow

`tests/test_live_application.py` is an opt-in end-to-end run. It starts the real local dashboard, selects the configured job in Playwright, reads the job description from the public site, calls the signed-in Codex CLI for JD analysis and resume tailoring, then uses signed-in Chrome to fill and submit the application. It uses a temporary SQLite database but does not mock the LLM, job site, browser, or application form. The test passes only when it sees a confirmed receipt, and it expects the source resume to start below 90% JD coverage.

This can submit an actual application to the selected employer. Set the following values for the specific role and local resume you intend to use:

```sh
export JOBS_AGENT_LIVE_TEST=1
export JOBS_AGENT_LIVE_SUBMIT='I understand this can submit a real job application'
export JOBS_AGENT_LIVE_JOB_URL='https://company.example/careers/job-id'
export JOBS_AGENT_LIVE_JOB_COMPANY='Company name'
export JOBS_AGENT_LIVE_JOB_TITLE='Exact role title'
# Supply the stored role metadata when the site has a public posting API:
export JOBS_AGENT_LIVE_ROLE_ID='ashby:board:job-id'
export JOBS_AGENT_LIVE_JOB_SYSTEM='ashby'
export JOBS_AGENT_LIVE_RESUME_PATH='/absolute/path/to/resume.pdf'
# Optional verified contact details used to fill the application form:
export JOBS_AGENT_LIVE_APPLICANT_NAME='Your name'
export JOBS_AGENT_LIVE_APPLICANT_EMAIL='you@example.com'
export JOBS_AGENT_LIVE_APPLICANT_PHONE='+15555555555'
export JOBS_AGENT_LIVE_ANSWER_BANK_PATH='/absolute/path/to/verified-answers.txt'
# Defaults to isolated Chrome using data/chrome-profile:
export JOBS_AGENT_LIVE_BROWSER_MODE='isolated'
export JOBS_AGENT_LIVE_CHROME_PROFILE_PATH='/absolute/path/to/data/chrome-profile'
```

Sign in to the Codex CLI and enable remote debugging for your signed-in Chrome profile, then run only this live test:

```sh
codex login status
.venv/bin/pytest -q tests/test_live_application.py -s
```

The test skips unless the live flag and exact submission acknowledgement are present. A role-system ID helps the app use the employer's public job API instead of a JavaScript shell page. If the employer form has unanswered required questions or evidence-backed coverage remains under 90%, the application will stop for review and the test will fail with the saved attempt details. The temporary database, tailored PDF, and diagnostics are kept in pytest's temporary directory and removed after the run.

## Durable tracking

Company records, discovered roles, queue entries, application attempts, and resume versions are kept in SQLite across restarts. The database path is printed in Application activity. Back up `data/jobs-agent.sqlite` along with `data/application-resumes/` if you want an external copy.

Use **Check company websites** in the dashboard or rerun `scripts/local.py refresh` when roles need updating. Avoid frequent refreshes because career sites may rate-limit requests.
