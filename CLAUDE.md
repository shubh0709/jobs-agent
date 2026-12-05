# Jobs Agent (private)

A personal system to speed up a job search: more job alerts in, better-targeted applications out.
**Private project.** It must never appear in any public repo, README, video, LinkedIn post or portfolio.
When it gets a git remote, use a **private** GitHub repo (never a branch of the public email-agent repo).

Status: not built yet. The first session is a brainstorm, then a plan, then small test-first steps.
**Urgent:** the current job ends in the first week of December 2026.

## Private job-search extension (the idea, in the owner's words)

- Subscribe to many more job alerts and maximise and optimise applications. It's urgent: the current job
  ends in the first week of December.
- More than summaries: workflows that help get applications submitted, with action points per role
  ("tweak your resume slightly for this one").
- Recruiter emails you can cold-email.
- "Many more ideas, need to brainstorm this with you."
- Separate from the email agent (which keeps running after a new job), but it can reuse its concepts.
- Private: never in the README, video, LinkedIn post or portfolio. Suggested: its own private repo.

Not brainstormed yet. Open questions for the first session: which sources it watches, what "help me apply"
means in practice, what stays manual (anything sent or submitted needs the owner's approval), and what it
reuses from the email agent.

## What can be reused from the email agent

The sibling project `../email-agent` (public repo `prerakhere/email-agent`) is running in production and has
working, tested pieces worth copying or adapting rather than rebuilding:

- **Gmail access**: OAuth client, refresh-token sign-in for unattended runs (`agent/auth.py`), reading a
  time window of mail, labels (`agent/gmail_client.py`). Job alerts already arrive as a category there.
- **LLM calls with LangChain**: prompt templates, structured output into Pydantic models, batching with a
  concurrency cap, content-filter retries (`agent/nodes/`, `agent/batching.py`, `agent/llm.py`).
- **LangGraph pipeline shape**: typed shared state, nodes, a conditional edge, per-stage progress logs
  (`agent/graph.py`).
- **Safety**: redaction before the model (`agent/redact.py`), prompt-injection defences, sending only to
  the owner, dry-run by default.
- **Digest email**: HTML email that survives Gmail and dark mode, with safety tests (`agent/digest_email.py`).
- **Azure deployment**: Functions with a timer trigger, Key Vault references via managed identity,
  Application Insights and an alert rule (`function_app.py`, `scripts/deploy.sh`, `scripts/push_settings.sh`).
- **Config pattern**: personal taste in a gitignored TOML file with strict Pydantic validation
  (`agent/profile.py`).

Azure OpenAI is already set up (deployment `gpt-4.1-mini`); a separate Function App would keep the two
projects independent.

## How the owner likes to work

- Explain in plain English. The owner is newer to LangChain, LangGraph, LangSmith and Azure and knows AWS
  well, so AWS comparisons help.
- Before each file change, command or commit, say in 1-2 sentences what it does and why; afterwards, say
  what changed. Don't chain several steps silently.
- When asked a question, answer it before doing anything else. Give a recommendation, not a long survey.
- Tests first, but not strict TDD: write the tests, run them, and iterate quickly without narrating each
  red-green step. Few commits: club work into roughly one commit per plan phase, and make a separate
  commit only where it is truly necessary.
- Ask before committing or pushing, and before anything that sends, submits, publishes or changes real data
  (emails, applications, labels, sheets, cloud resources). Never claim something works until it's verified.
- Commit messages: generic technical "why". No "(TDD)", no personal circumstances (job search, interviews).
  Use "for now" for temporary behaviour.
- If the project keeps a WORKLOG.md: milestones, results and decisions only; propose the exact lines first.

## Secrets and git

- Never read, print or commit secret files (.env, token*.json, credentials*.json, local.settings.json, private
  keys). Never bypass a denied permission; ask the owner to run the command instead.
- Personal repos (GitHub user `prerakhere`) push through the SSH alias `github-personal`:
  `git@github-personal:prerakhere/<repo>.git`. The default github.com host and the `gh` CLI use a work
  account. Read only `~/.ssh/config`, never key files.
