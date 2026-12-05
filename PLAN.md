# Jobs Agent plan

Written 2026-11-14. Private project; see CLAUDE.md for the rules.

## Goal

One Google Sheet tab, **Today**, that lists the actions worth doing each day, fed by two lanes:

- **Lane A, targeted (10+ a day):** fresh role at a listed company → who can be reached there →
  referral ask → apply → cold email to the recruiter → follow-up.
- **Lane B, volume (50 to 100 a day):** every job alert email in one de-duplicated queue with apply links.

Filtering is loose on purpose: any software role in Pune, Bangalore or remote India, roughly 3 to 8 years.
Effort goes into reaching people, not into matching titles.

## Decisions

| Topic | Choice | Why |
|---|---|---|
| Language and tools | Python 3.12, uv, pytest, ruff | Same as the email agent, so code copies over cleanly |
| Where it runs | Laptop commands first, AWS Lambda on an EventBridge schedule in phase 8 | Results in days; deployment adds nothing until the output is proven useful |
| LLM | AWS Bedrock through LangChain (`langchain-aws`), a small fast model | AWS preference; owner already knows Bedrock |
| Source of truth | DynamoDB from phase 0 | Works the same from the laptop and Lambda, so no migration; the program never overwrites manual sheet edits |
| Screens | The existing "Interviews 2026" sheet first (new tabs added), a dashboard in phase 5 | Both are views of the same records; old tabs stay untouched |
| LangGraph | Only for the careers-site agent | It is a loop with retries; the Gmail and alert pipelines are straight lines and stay plain functions |
| Gmail | Copy the email agent's sign-in and client; new token for this project | Tested code; separate token keeps the two projects independent |
| Outbound | Never sends or submits. Emails are created as Gmail drafts; LinkedIn messages are text in the sheet | Owner approves everything that leaves |
| LinkedIn | No logged-in automation. Links and drafts only | An account restriction now would cost more than the time saved |

## New sheet tabs

- **Today**: one row per action (ask referral, apply, cold email, follow up, call back), ranked.
- **Pipeline**: one row per company and role in progress: stage, last contact, next action, due date.
- **Recruiters**: every recruiter or hiring contact: company, email, phone, last contact, source.
- **Roles**: fresh roles from careers pages (Lane A).
- **Queue**: roles from alert emails (Lane B).
- **Calls**: quick notes captured from the phone.

Existing tabs kept and read: Companies, people. Existing Openings and Applications are left as they are.

## Data model (kept dashboard-ready)

DynamoDB holds the records; the sheet and the dashboard only display them.

- **Company**: name, tier, careers-site recipe (listing URL, hiring system, how to read it), last read.
- **Role**: company, title, location, link, source (careers page or alert), first seen.
- **Contact**: person, company, email, phone, kind (network, recruiter, LinkedIn), last contact.
- **Application**: company, role, stage, history of events, last contact.
- **Action**: type (ask referral, apply, cold email, follow up, call back), priority, status, due date,
  draft text, links to the role and contact. Today and the dashboard are both lists of open actions.
- **Processed**: ids of emails and jobs already handled, so nothing is done twice.

Status changes the owner makes in the sheet are read back into the Action and Application records.

## Phases

Each phase is built test-first in small commits and ends with something checked against real data.

### 0. Skeleton
- Private git repo, `.gitignore` for secrets, uv project, pytest and ruff.
- Copy from `../email-agent` with their tests: `auth.py`, `gmail_client.py`, `sheets_client.py`,
  `batching.py`, `redact.py`, the profile config pattern.
- A Bedrock LLM builder in place of the Azure one.
- One DynamoDB table (on-demand billing) and a small storage module with tests.
- **Done when:** tests pass, a dry-run command prints the subjects of five recent emails, and a record
  can be written to and read from the table.

### 1. Recruiter list and tracker from Gmail
- Pre-filter job-related mail by sender and keywords (no LLM cost for the rest).
- LLM extracts per email: company, role, person, email, phone, stage, date, next step.
- Merge by company and role; backfill the past 20 days once (back to the start of the
  notice period), then run daily.
- Write Recruiters and Pipeline; flag anything quiet for 3 days or more.
- **Done when:** the owner checks ten known threads in the sheet and the rows are right.

### 2. Careers-page watcher
Discover once, read daily:

- **Discover (agent, once per company).** A headless browser (Playwright) driven by an LLM in a LangGraph
  loop starts from the company's name, finds its site and navigates to the real job listing. The
  careers URLs already in the sheet are mostly wrong or dead, so they are hints at most. It saves a
  recipe on the Company record: listing URL, hiring system, how to read the list. Step limit and
  gentle pacing.
- **Read (plain code, daily).** Uses the saved recipe. Readers for the common hiring systems with
  structured feeds first (Greenhouse, Lever, Ashby, SmartRecruiters, Workday), then a generic reader for
  listing pages the agent mapped.
- **Repair.** A company whose read fails, or returns nothing for several days, goes back to the agent.
  Sites that block automated browsers are marked "manual" with their link.
- Loose filter, de-duplicate by job id, write Role records and the Roles tab. Tier A first.
- **Done when:** for five tier A companies, the Roles tab matches what their careers pages show.

### 3. Today tab
- Action records are created each morning from applications with follow-ups due, new roles (companies
  with a contact first) and call-backs. The Today tab lists the open ones.
- Ranking: tier, whether a contact exists, how fresh the role is.
- **Done when:** the owner works from it for one day and says what is missing.

### 4. Contact finder and drafts
- Per role: contacts from people and Recruiters; LinkedIn links for recently active employees,
  2nd-degree connections and alumni (link formats to be verified first).
- Drafts: referral ask (text in the sheet), cold email and follow-ups (Gmail drafts). Facts come only
  from the resume.
- Recruiter addresses that are guessed from a company pattern are labelled as guesses.
- **Done when:** five real roles each have a usable contact list and drafts the owner would send.

### 5. Dashboard
- A private web page behind a login: the most important actions first, each with its draft (reply, cold
  email, referral ask) readable in full, and buttons to mark done or snooze.
- Static site on Amplify Hosting, single-user login (Cognito), a small Lambda API over the same
  DynamoDB records. No new data model.
- **Done when:** the owner can do a full day's actions from the page on laptop and phone, and the page
  cannot be opened without signing in.

### 6. Alert queue (Lane B)
- Parse alert emails from Naukri, LinkedIn, Instahyre, Cutshort and Wellfound into Queue.
- De-duplicate across sources and against Roles and Pipeline.
- **Done when:** one day's alerts appear once each, with working apply links.

### 7. Call capture
- A three-field Google Form on the phone's home screen (number, name, company) writing to Calls.
- Match numbers against Recruiters phone numbers.

### 8. AWS deployment and weekly numbers
- Lambda on an EventBridge schedule, Secrets Manager, a CloudWatch alarm on failures.
- Weekly counts by channel: applications, replies, interviews, shown on the dashboard.

### Later
- Bangalore product companies added to Companies with a pay band.
- Three base resumes (backend Java, full stack, AI engineer) and per-role tweak suggestions.

## Needed from the owner

- An AWS profile to use and Bedrock model access in that account.
- A one-time Google sign-in for this project's token (read mail, create drafts, edit the sheet).
- Approval before the first write to the sheet, and before each commit and push.
- A private GitHub repo under `prerakhere` when a remote is wanted.

## Manual, in parallel (no code)

- Start reaching out to the saved network using the people tab.
- Turn on job alerts on LinkedIn, Instahyre, Cutshort and Wellfound; finish the Wellfound profile.
- Refresh the Naukri profile daily.
