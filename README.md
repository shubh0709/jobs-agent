# Jobs Agent: operating guide

Private project. See `CLAUDE.md` for the rules and `PLAN.md` for the original plan.

## Run locally without AWS or Google

See [run_app.md](run_app.md) for copy-and-paste commands and when to use each one.

This mode reads the 38 companies in `companies.toml`, saves discovered roles and dashboard
actions in a local SQLite database, and serves the dashboard on your laptop. The data remains
available after the process stops. PostgreSQL is also supported if you already have a database.

From the project root, with Python 3.12 or newer installed, run these commands once to set up
the app:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[local]'
test -f .env || cp .env.example .env
```

The last command preserves an existing `.env` file. To populate roles and start the dashboard,
run:

```sh
.venv/bin/python scripts/local.py refresh
.venv/bin/python scripts/local.py serve
```

Open the `Dashboard:` URL printed by `serve` (normally `http://127.0.0.1:8765`). If that port
is occupied, the app automatically uses a free local port and prints its actual URL. Press
Ctrl+C in that terminal to stop the server. On later visits, run only
`.venv/bin/python scripts/local.py serve`; use **Check career sites** in the dashboard to refresh
roles. You can also run the `refresh` command again from a separate terminal. Use `--port 9000`
only when you need a specific port; an occupied explicit port produces an error. The server binds
only to the laptop's loopback address. The other run button is hidden in this mode. Use
**Companies** to add employers, import a `.csv`
or `.xlsx` sheet, and pause or resume searching each company. Existing company and job records
remain in SQLite. Avoid repeated refreshes: some feeds rate-limit frequent requests.

The **Roles** tab shows when each job was searched, with search, filters, sort orders, and bulk
selection. The dashboard's **Career sites activity** panel streams each discovery and feed result as the
refresh runs, then shows the Today and save steps. The live output contains observable actions,
counts and errors; model private reasoning is not available to the app.

### Streamlit overview and MCP

The optional Streamlit view shows action, role, application, and queue summaries with a role
search and tier filter. It reads the same local database. Start it separately with:

```sh
.venv/bin/python -m streamlit run streamlit_app.py --server.headless=true --server.address=127.0.0.1 --server.port=8502 --server.enableAgentApi=true
```

Open `http://127.0.0.1:8502`. Its MCP endpoint is
`http://127.0.0.1:8502/_stcore/agent/mcp`; register it in Codex with
`codex mcp add jobs-streamlit --url http://127.0.0.1:8502/_stcore/agent/mcp` if it is not
already listed by `codex mcp list`. The MCP connection works while this Streamlit process is
running. The existing dashboard remains the place to edit records and prepare applications.

Use **Settings** to upload a PDF, DOCX or TXT resume, or save its Google Drive link. For
application answers, save a Google Doc link or upload an exported PDF, DOCX or TXT file.
To open the resume or answer bank settings, append `/#resume` or `/#answers` to the printed
dashboard URL.
Private Drive links need one-time Google sign-in:
upload a Desktop OAuth client JSON in Settings, then click **Connect Google Drive**. The
dashboard reads the links again when a Chrome application queue starts. If Drive is unavailable,
it can use only a previously saved snapshot of the same Doc and marks that run accordingly.
In **Roles**, choose **Isolated Chrome** for a persistent separate profile, or **My signed-in Chrome**
to use your existing Chrome tabs and company sign-ins. The latter requires Remote Debugging
enabled at `chrome://inspect/#remote-debugging` and Chrome's connection approval. Turn it off
when finished. In **Settings**, **Open isolated Chrome for Google sign-in** opens the separate
profile for a one-time Google and career-site sign-in. The dashboard's Google Docs/Drive OAuth
token is separate from either browser profile. In **Roles**, select jobs from
the tracked companies, paste direct job links (one per line), or use both, then start the
queue. It fills fields that match verified answers and uploads the selected resume.
Choose **Submit complete applications automatically** to have the queue click a single
clearly labelled final Submit control when every required field passes browser validation.
A visible receipt marks the role applied. The queue can follow up to five clear Next or
Continue steps. If the site has missing questions, an unclear step or submit button, or
no visible receipt, its tab stays open and the role's
status shows what needs attention. Direct links remain in Roles for follow-up; repeat
queues skip roles already marked applied. Per-role manual submission is disabled by default. To allow it, enable
**Allow submission after I confirm each prepared role**, review a completed role's Chrome
tab, then use **Submit after confirmation** on that role in **Roles**. The app clicks a final
Submit control only when exactly one is clearly labelled and the form passes its required
field checks. Check the browser for the site's receipt after clicking.
The local Chrome queue uses the extracted text from the uploaded PDF, DOCX or TXT resume. For each
job it reads the description, tailors the resume as plain text, renders a searchable PDF locally
with ReportLab, saves it under `data/application-resumes/`, and uploads that exact PDF. Relevant career examples from the saved
answer bank can support the wording, and examples in a job description are scored as alternatives
where the posting presents them that way. Before editing, it separates requirements already on the resume,
requirements supported by answer-bank passages, and requirements with no supporting evidence.
It stops before automatic submission when the description cannot be read,
the compiled PDF reads below 90%, or the resume upload cannot be confirmed.
For a PDF below 90%, it fills the form and leaves the tab open for review.
Each role is scored against its own quoted JD requirements. The score
is a keyword coverage measure, not a guarantee of ATS or recruiter relevance. Uploaded PDF,
DOCX, or TXT resumes remain available for manual applications outside the Chrome queue.
Application activity shows baseline coverage, the detected evidence-backed ceiling, PDF coverage,
and remaining gaps. Select **Regenerate tailored resumes** when starting a queue to retry a saved
low-coverage draft with the current reference resume and answer bank.

The Chrome application queue uses the locally installed Codex CLI, signed in with ChatGPT.
Run `codex login` once and check `codex login status` before starting the queue. Resume
generation does not use an OpenAI API key.

For role-specific resumes, upload a PDF, DOCX or TXT resume in **Settings**. Each prepared role has a
downloadable resume version in **Roles**. If you apply outside the Chrome queue, attach the
exact resume used to that role before marking it applied.

Local resume suggestions and the Chrome queue's role-specific resume tailoring use Codex
with ChatGPT sign-in. The original AWS deployment keeps its configured model provider.
Application tracking, recruiter mail, job-alert mail and Gmail drafts need Gmail access,
so they stay empty or unavailable in this mode.

### Standalone resume tailoring

The tailoring module can be called directly with a full JD and a current PDF, DOCX, TXT, or
LaTeX resume. It returns a normal, searchable PDF by default, without a LaTeX conversion step,
and reports measured coverage for concrete JD requirements. It uses the current resume plus
optional verified career evidence; it will not invent claims to reach 90%. If evidence supports
a lower score, it returns the best supported PDF and lists the gaps.

    uv run python scripts/tailor_resume.py --jd job-description.txt --resume resume.pdf \
      --title "Senior Backend Engineer" --company "Example Co" --output tailored-resume.pdf

Add `--career-evidence career-examples.txt` to supply additional verified work examples. The
optional `--latex` switch selects the legacy LaTeX compiler path. The
local `data/resume-tailoring.log` and `data/resume-tailoring.jsonl` files record stage timings,
counts, decisions, hashes, and failures without storing resume/JD text. Set `LANGSMITH_API_KEY`
and optionally `LANGSMITH_PROJECT` to enable LangSmith tracing (default project:
`resume-tailoring`). LangSmith traces include the supplied JD and resume content, so enable it
only when remote storage of those materials is acceptable. The default PDF path uses the signed-in
Codex CLI (`codex login`) and the ReportLab PDF renderer. The optional LaTeX path uses the isolated
Docker worker described above.

To use PostgreSQL instead of SQLite, set `STORE_BACKEND=postgres` and `DATABASE_URL` in `.env`.
The app creates a `records` table automatically. Keep the connection string in `.env` because it
may contain a password. Use the same `.env` with `refresh`, `serve`, and `push_resume.py`.

## Original AWS and Google workflow

## What runs by itself

Every day at **7:00 am India time**, a function in AWS (`jobs-agent-daily`) does this in about two
minutes:

1. Reads the last 2 days of Gmail and updates applications and recruiter contacts. This is the only
   step that uses an AI model, and only for mail that looks like a real hiring conversation.
2. Turns job-alert mail (Naukri, LinkedIn, Instahyre, Cutshort) into the Queue.
3. Reads the job feeds of every company it can, and keeps software roles in India posted in the last
   30 days.
4. Rebuilds the Today list, stores everything for the dashboard, and refreshes the sheet tabs.

If a run fails, a CloudWatch alarm emails you.

## Day-to-day: the dashboard

Open the dashboard address (printed by `scripts/deploy.sh`) and sign in.

| Button | What it does | Cost |
|---|---|---|
| **Check career sites** | Reads only the company job feeds and rebuilds Today. Under a minute. Roles that appeared since the previous check get a **New** badge. | Nothing |
| **Refresh all** | The full daily run, now. | Under Rs. 1 |
| **Done** | Moves an item to the Done section (kept 7 days). **Undo** brings it back. | Nothing |
| **More… > Dismiss** | "I am not doing this." The card moves to the Dismissed section (kept 7 days, with Undo) and is not counted as done. | Nothing |
| **Close…** (Pipeline entry, or More… on a Today card) | Closes the application with a reason. It moves to Pipeline > Closed and stops producing cards. **Reopen** brings it back, and so does a new mail from the company. | Nothing |
| **Interview done** (Pipeline entry) | Says the interview has taken place. Nothing is asked of you for 3 days, then one follow-up is suggested. | Nothing |
| **Create Gmail draft** | Puts the card's message in Gmail Drafts as a reply in the thread. Never sends. | Nothing |
| **Suggest resume tweaks** | Compares the job with your resume. Saved after the first time. | About Rs. 0.2, once per role |
| **LinkedIn links** on a role card | Open ordinary LinkedIn searches: people you already know there, former colleagues, alumni, engineers in India, hiring posts. You send every request and message yourself. | Nothing |
| **Log this ask** (role card, or the Referrals tab) | Records who you asked for a referral. After 3 quiet days Today suggests one nudge; the same person is never logged twice. | Nothing |
| **Save call**, **Who is this?**, notes | Stored in the database. | Nothing |

Do not press the two run buttons repeatedly: each run reads every company feed, and some sites
rate-limit after several reads in a short time.

An application with no mail for 21 days closes by itself as "no response", and a rejected one closes at
once, so the Active view of the Pipeline holds only what is live.

## Things you run yourself

All commands are run from the project folder.

| When | Command |
|---|---|
| You changed `profile.toml` (phone, resume link, notice period, pay) | `scripts/push_params.sh` |
| You changed `resume.txt` | `uv run python scripts/push_resume.py` |
| You changed `templates.toml`, `companies.toml` or any code | `scripts/deploy.sh <your email>` |
| You want the daily run at different times | `scripts/deploy.sh <your email> "cron(0 7,15 * * ? *)"` (7 am and 3 pm) |
| You want a new dashboard password | `scripts/push_params.sh --new-dashboard-password` |
| You want a new "run now" link token | `scripts/push_params.sh --new-run-token` |
| The alarm says the run failed because Google sign-in expired | `uv run python scripts/sign_in.py`, then `scripts/push_params.sh` |
| You added companies and want their job feeds found | `uv run python scripts/careers.py discover --save` |
| You want a deeper search for feeds on sites built with JavaScript | `uv run python scripts/careers.py discover --browser --save` (20 to 30 minutes) |
| You want to check every live service from the laptop | `uv run python scripts/check.py` |
| You want to run the tests | `uv run pytest -q` |

The test suite has 50 cases, including four Playwright browser journeys against a temporary local
dashboard and SQLite database. Install a browser once with `uv run python -m playwright install chromium`
if Playwright cannot find one. On macOS, the browser tests also use an installed Google Chrome.

The three steps of the daily run can also be run one at a time from the laptop, which is useful for
looking at results without saving anything (each is a dry run unless you add `--save`):

```
uv run python scripts/track.py --days 2            # mail -> applications and contacts
uv run python scripts/careers.py read --days 30    # company feeds -> roles
uv run python scripts/today.py                     # the action list
```

## Where things live

| What | Where |
|---|---|
| Companies to watch, their tier and your connections | The **Companies** tab of the Google Sheet |
| Extra companies | `companies.toml` |
| Your standard details for messages | `profile.toml` (not in git) |
| Message wording | `templates.toml` |
| Your resume text for suggestions | `resume.txt` (not in git) |
| Local settings (AWS profile, region, model, table, sheet id) | `.env` (not in git) |
| Google sign-in token | `token.json` (not in git) |
| All records | DynamoDB table `jobs-agent` |
| Secrets in AWS | Parameter Store, under `/jobs-agent/` |

The sheet's Pipeline, Recruiters, Today, Queue and Calls tabs are copies of what the dashboard shows.
Only the Companies tab is read by the system.

## What it never does

- It never sends an email or a message, and never submits an application. Drafts are created; you
  send them.
- It never logs in to LinkedIn or reads LinkedIn pages. The LinkedIn links are ordinary searches you
  open yourself.

## When something looks wrong

| Symptom | Likely cause and fix |
|---|---|
| The header says mail or career sites were last checked yesterday | The run failed. Check the alarm email; `uv run python scripts/check.py` shows which service is failing. |
| Drafts are missing your resume link or notice period | `profile.toml` was edited but not pushed: `scripts/push_params.sh`. |
| A company shows no roles | Its feed may have no software roles in India this month, or no feed was found. `data/companies_report.json` (written by `careers.py discover`) lists each company's hiring system. |
| "The job description could not be read" | Some job sites do not serve the text. Paste the description into the box that appears. |
| A feed error mentions HTTP 429 | The site is rate-limiting. It clears by itself; avoid extra runs for a few hours. |
| A new company's feed belongs to someone else | Remove it from the sheet or `companies.toml`, or add the right recipe to `KNOWN` in `agent/discover.py`. |

## Costs

The design keeps AI use to two places (reading hiring mail, and resume suggestions on demand), so the
expected total is well under Rs. 100 a month. An AWS budget alert is set at 8 USD a month for the whole
account. It warns by email; it does not stop anything.
