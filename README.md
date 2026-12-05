# Jobs Agent: operating guide

Private project. See `CLAUDE.md` for the rules and `PLAN.md` for the original plan.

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
