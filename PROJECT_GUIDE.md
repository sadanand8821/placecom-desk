# Placecom project guide

This is the current, source-based guide to the Placecom placement desk. It is intended
to help a new engineer or another LLM understand the application, its workflows, data,
integrations, and operational scripts without needing access to private student records
or credentials.

The guide describes the current implementation, not every historical design. `backup/`
contains older snapshots; those are not active application pages. Never copy `.env`,
private files under `data/`, database contents, or logs into prompts, issues, or commits.

## What the application does

Placecom is a Streamlit placement-committee and student job-search desk, focused on
MBA candidates and India-based opportunities. It combines:

- Student profile and target-role management.
- Company hiring counts, company-to-student matching, hiring-change signals, and saved
  job listings.
- Individual job matching, resume checks, interview preparation, and study progress.
- A committee cohort view, company ownership, contact management, and outreach tracking.
- Case competitions, graduate programmes, external job listings, and hiring news.
- Run budgets, activity history, scheduled refreshes, and mock mode for safe testing.

It does not automate LinkedIn, scrape LinkedIn, or send outreach messages. Contact
profiles can be imported from a user-provided PDF or pasted text; outreach is drafted
and tracked for a human to send.

## Start the application

The entry point is `app/main.py`. Dependencies are pinned in `requirements.txt`.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app/main.py
```

`RUN_MODE` defaults to `mock`. Mock mode uses fake model/data clients and a separate
SQLite database, normally `data/placecom_mock.db`. It needs a mock database copy to
contain useful records. `python scripts/reset_mock_db.py` copies `data/placecom.db`
to that mock database; this copies its data too, so only do this when that is
appropriate for the machine and users of the mock environment.

Set `RUN_MODE=cheap` or `RUN_MODE=full` to use live integrations. Live modes require
the relevant credentials and may spend model tokens or Crustdata credits. Read the
configuration and budgets below before running live pipelines.

## Application navigation and features

Navigation is registered in `app/main.py`. The sidebar also selects the student
whose personal views are being displayed and can show page-build timings.

### Placecom / committee pages

| Page | What it is for |
| --- | --- |
| **Today** (`app/views/today.py`) | Committee workbench for due follow-ups, recent activity, open work, run history, and items needing attention. Links into the pipeline and outreach workflows. |
| **Pipeline** (`app/views/pipeline.py`) | Company relationship pipeline: review companies, ownership, contacts, outreach status, and follow-up work. |
| **Outreach desk** (`app/views/outreach.py`) | Add contacts from a saved LinkedIn-profile PDF or pasted profile text; review extracted facts; view a contact-specific brief; draft and track outreach, its status, next action, date, and event history. It does not send messages. |
| **Cohort** (`app/views/cohort.py`) | Committee-wide student readiness and role coverage; examine student profiles/roles and suggest or resolve target-role suggestions. Readiness is informed by role demand and job coverage, setup state, document conflicts, and assigned coordinator/member. |
| **Agents** (`app/views/agents.py`) | Inspect pipeline/agent run activity, budget usage, recent failures, and status; initiate or manage supported runs from the UI. Mock mode restricts live-only actions. |

### Student pages

All student pages use the selected student from the sidebar.

| Page | What it is for |
| --- | --- |
| **My day** (`app/views/student_today.py`) | Student-facing summary of relevant hiring/news, recommended next steps, saved items, and personal activity. |
| **My plan** (`app/views/plan.py`) | View the selected student's profile, skills and background; add, remove, or reprioritize target roles; check market demand; request role suggestions; accept or dismiss suggestions from the committee; review document conflicts. |
| **Companies** (`app/views/companies.py`) | Ranked companies with match-score explanations, sector/search/hiring/alumni/rising filters, company detail, hiring history, open roles, MDI alumni, committee owner, and a reorderable personal shortlist. Users can look up a company by website and add it to tracking. Fetching job postings is a credit-consuming action. |
| **Roles** (`app/views/roles.py`) | Ranked open jobs with match details, filters, and role detail. For stored job listings, build an interview-preparation brief, mark study topics complete, review likely questions and interview stages, and compare the student's resume with the posting. Adzuna listings link to the source; their short extracts do not support full preparation briefs. |
| **Case competitions** (`app/views/casecomps.py`) | Search and browse business/case competitions, deadlines, eligibility, organizer, links, and stated PPO/PPI outcomes. Includes Unstop-sourced business opportunities. |
| **Programmes** (`app/views/programmes.py`) | Browse off-campus MBA/graduate/leadership/management programmes, application windows, eligibility, tracks, locations, and source links. Data can come from web scouting and company job postings. |
| **Hiring news** (`app/views/news.py`) | Browse collected public-feed headlines classified for MBA-relevant hiring signals and linked to their source. |

## How matching and core workflows work

### Student profile and target roles

Student documents are read from a configured student source folder (typically a
subfolder under `data/students/`) or the individual workspace under `data/me/`.
Profile extraction supports PDF, DOCX, TXT, and Markdown. The profile includes
experience, functions, industries, education, roles, skills, achievements, and
target-role details. The profile agent compares a resume with a one-pager and records
disagreements rather than silently choosing one source. The UI can show those
conflicts for correction.

Target roles are explicit. A domain qualifier can be a strict filter or a preferred
scoring signal; the student's or committee's saved choice takes precedence. Generic
titles that cannot be searched are not counted. The decisions and unresolved product
questions are recorded in `docs/DECISIONS.md`.

### Company ranking

`placecom/agents/matcher.py` ranks tracked companies using a deterministic,
Python-based score with four weighted components:

- Role demand: 30 points.
- Role focus: 25 points.
- Industry fit: 25 points.
- Overall hiring activity: 20 points.

The result is based on stored hiring snapshots and the student's profile and role
families. The UI can optionally ask a model to provide a short factual explanation;
the score itself is not generated by an LLM.

### Hiring monitoring and company pipeline

The hiring monitor makes grouped Crustdata job-count requests for tracked companies
and role families, then saves dated snapshots. Counts use exact-phrase matching and
are intended as market signals, not a guarantee that a specific role is still open.
The company graph can also:

1. Discover companies for under-covered role terms.
2. Refresh hiring counts.
3. Compare snapshots and save hiring-rise/drop signals.
4. Fetch listings for companies with rising hiring (when enabled).
5. Identify students affected by new companies or role-family changes and re-rank a
   limited number of them.

Hiring history comparisons start at the configured baseline date; the current value
is in `placecom/config.py`.

### Job listing and matching

`placecom/agents/job_lister.py` fetches postings for target companies and role
families, records open/closed state and metadata, and limits fetched postings by a
credit cap. `placecom/agents/job_matcher.py` scores individual stored listings with
five deterministic factors: seniority, keywords, domain, role family, and company
match. Duplicate company/title listings are consolidated for display.

The shortlist fetcher refreshes listings for companies a student has shortlisted,
subject to staleness and budget rules. Adzuna is a separate, free-developer-key
source of external listings; its records are stored separately and do not provide
the full posting description required by preparation features.

### Preparation and resume checks

For a stored job, the preparation agent creates a brief with a fit summary,
requirements classified as met/partial/gap, strengths to lead with, a study plan,
likely questions, and interview-process notes. Optional web research consumes more
LLM budget. Topic completion is stored per student/job.

The resume advisor extracts role terms from a job posting, checks which terms appear
in the student's resume, gives cautious suggestions for missing terms, may suggest
truthful rewording, and performs basic resume-format checks. It explicitly warns
against claiming experience or skills the candidate does not have.

### Cohort readiness and committee pipeline

The cohort model combines candidate profile/role configuration, role demand and
stored-listing coverage, setup state, conflicts, committee member and related
signals. The UI supports reviewing the cohort and suggested roles. The operational
readiness result is not the same as a job offer probability.

### Contacts and outreach

Contact intake extracts structured facts from a user-provided profile PDF or pasted
text, including work history, current role and alumni/contact classifications. The
user reviews and saves the result. Contact briefs collect the ask, candidate(s) to
put forward, current company context, and shared connections. Committee members can
draft and manage outreach and record events; actual sending remains outside the app.

### Case competitions, programmes, and news

- **Case competitions:** web-search results are persisted before extraction so a
  later run can process already-paid search results. Records are validated against
  the collected evidence, deadlines refresh status, and selected PPO/PPI claims can
  be checked against the source page. Unstop ingestion is a separate no-LLM reader.
- **Programmes:** a parallel scout workflow finds direct-application programmes,
  extracts and validates structured records, checks selected claims at source pages,
  and closes expired entries. A separate Crustdata programme finder searches large
  companies' job postings for programme-style titles and extracts links and
  eligibility evidence.
- **News:** public RSS/Google News feeds are collected, keyword-filtered, deduplicated
  and classified in batches for placement-relevant hiring news. Each item retains a
  source link and publication details.

## Architecture and important modules

### Main code layout

| Path | Responsibility |
| --- | --- |
| `app/main.py` | Streamlit setup, navigation, optional shared-password gate, student selector, page timings. |
| `app/views/` | The twelve UI pages listed above plus shared UI/page helpers in `common.py`. |
| `placecom/config.py` | Environment loading, database URL, integrations, run modes, caps, role families, privacy and hiring baseline. |
| `placecom/db.py` | Shared SQLAlchemy engine, core schema, DB initialization, company seed loader. |
| `placecom/graphs/` | LangGraph orchestration for student, company, news, case-competition, and reusable programme-scout pipelines. |
| `placecom/agents/` | Feature logic: matching, extraction, hiring, discovery, listing fetch, contacts, resume/prep, news, competitions, programmes, Adzuna and Unstop. |
| `placecom/tools/` | Crustdata client, live LLM client and deterministic mock clients. |
| `placecom/` (other modules) | Persistence and shared domain operations for students, roles, cohort, shortlist, pipeline, signals, news, competitions, programmes, progress, activity, run logs, rankings, timings and usage. |
| `scripts/` | Interactive/manual commands, scheduled dispatcher, imports, diagnostics and smoke tests. |
| `docs/DECISIONS.md` | Agreed product rules and pending role/search decisions. |
| `backup/` | Historical source snapshots; not the current app implementation. |

### Graph workflows

- **Student graph** (`placecom/graphs/student.py`): load/rebuild profile → keep or
  suggest roles → rank companies → optionally fetch listings for gaps → score jobs.
- **Company graph** (`placecom/graphs/company.py`): optional company discovery →
  hiring counts → change detection → optional listing fetch → affected-student
  selection → re-ranking.
- **News graph** (`placecom/graphs/news.py`): collect and persist feed items → score
  batches of unscored headlines.
- **Case-competition graph** (`placecom/graphs/casecomps.py`): plan queries → search
  and save notes → extract/validate → upsert and refresh deadlines → optionally
  verify selected claims.
- **Scout graph** (`placecom/graphs/scout.py`): shared workflow for programme search,
  extraction, validation, upsert, status refresh, and selected source-page checks.

Each graph step is recorded in run activity and obeys a per-run budget. Paid web
search notes are saved so an interrupted run can process them later.

## Data model and local files

The core schema in `placecom/db.py` includes:

- `companies`, `hiring_snapshots`, `job_listings`, `alumni`.
- `students`, `members`, `ownership`, `contacts`.
- `outreach`, `outreach_events`, `prep_briefs`, `run_log`.

Feature modules add related tables for activity/events, LLM usage, saved rankings,
shortlists, hiring signals, contact profiles, external job listings, prep progress,
programme/case-competition/news records, and shortlist-fetch history. Table creation
is performed by the relevant modules and `init_db`; this is not a migration-managed
schema at present.

Typical local data layout (contents intentionally not documented):

- `data/placecom.db`, `data/placecom_mock.db`: live and mock SQLite databases unless
  `DATABASE_URL`/`MOCK_DATABASE_URL` point elsewhere.
- `data/companies_seed.csv`: confirmed company seed rows.
- `data/companies_mdi.csv`: company import/identification input for the resolver.
- `data/students/`: student-specific source folders and documents.
- `data/me/`: individual profile inputs and generated profile/output files.
- `data/`: other ignored local inputs, exports, fixtures and diagnostics.
- `logs/`: scheduled, import, LLM, and page-timing logs.

Private records and generated outputs are local operational data, not source
documentation. Inspect their purpose from code; do not include their contents in a
project guide or send them to an external model.

## Configuration, external services, and privacy

`placecom/config.py` loads `.env` using `python-dotenv`. The names below are
configuration keys only; values belong in the local environment or secret store,
never in this guide.

| Variable | Purpose |
| --- | --- |
| `RUN_MODE` | `mock`, `cheap`, or `full`; defaults to `mock`. |
| `DATABASE_URL` | Live/current SQLAlchemy database URL; defaults to `data/placecom.db`. |
| `MOCK_DATABASE_URL` | Optional override for the mock database URL. |
| `CRUSTDATA_API_KEY` | Crustdata company, hiring-count, alumni, and listing integration. |
| `GROQ_API_KEY` | Active Groq model/search integration used by the configured fallback chain. |
| `XAI_API_KEY` | Key recognized by the provider configuration; the current default LLM fallback chain is Groq-based. |
| `GROQ_MODEL`, `XAI_MODEL` | Provider model settings. |
| `LLM_PROVIDER` | Provider setting in config; the actual current run client uses its mode-specific chain. |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Adzuna job-search integration. |
| `APP_PASSWORD` | Optional temporary shared-password gate for the Streamlit app. |
| `NEON_DATABASE_URL` | Default target for the database-copy utility. |

Live provider integrations:

- **Crustdata:** company identification, job counts/listings, and alumni discovery.
- **Groq/OpenAI-compatible API:** structured extraction, role suggestions, brief
  generation, classification, and web-search tool use in full mode.
- **Adzuna:** external job search (developer credentials required).
- **Unstop:** public listing reader for relevant business/case competitions.
- **Public RSS/Google News feeds:** hiring-news collection.

No LinkedIn scraping or automation is implemented. PDFs and profile text are
user-provided sources. `SEND_PERSONAL_DATA_TO_LLM` is false in current configuration;
the live LLM client redacts email addresses and phone numbers in prompts. This is a
specific safeguard, not a guarantee that arbitrary personal information in a
document is removed. Do not send sensitive documents to a live model without
reviewing what the feature transmits.

### Run modes and default caps

| Mode | Model/data clients | Default hard limits per run |
| --- | --- | --- |
| `mock` | Fixture-backed mock LLM and Crustdata clients; local mock DB. | 500 calls, 10,000,000 tokens, 0 Crustdata credits, 200 graph steps. |
| `cheap` | Groq `openai/gpt-oss-20b`; web search disabled. | 12 calls, 40,000 tokens, 2 credits, 40 steps. |
| `full` | Configured fallback chain (currently Groq 120b then 20b); search uses the 120b model. | 40 calls, 150,000 tokens, 15 credits, 80 steps. |

Individual scripts and scheduled jobs can set narrower or different limits. Always
check the command's `--help` and source before assuming the table is its effective
limit. Crustdata listing reads are charged; the listing fetcher and relevant UI flows
use a credit cap. Model and credit usage is recorded by the usage/activity modules.

The optional `APP_PASSWORD` check is a temporary shared-password gate, not a
per-user authentication/authorization system. The app comments identify Google
login as a future replacement.

## Scheduled jobs

On macOS, `scripts/install_schedule.py` installs/removes launchd jobs that call
`scripts/scheduled.py`. Current configured intervals:

| Job | Schedule |
| --- | --- |
| Hourly company pipeline | Every hour. |
| Daily company pipeline | 09:15 local time; also runs shortlist fetching after the daily graph. |
| Daily reranking | 07:00. |
| Adzuna refresh | 08:30. |
| Programme finder | 09:45. |
| Case competitions | 10:15. |
| Programme scout | 11:15. |
| Hiring news | Every 3 hours. |
| Unstop reader | Every 6 hours. |
| Student onboarding | Every hour. |

The dispatcher uses a lock to avoid overlapping scheduled runs, logs to `logs/`,
records database run summaries, retries selected dropped database connections once,
and skips repeated case-competition/programme scans within their configured window.
The exact graph, budget, and eligibility rules are in `scripts/scheduled.py`; the
installation times are in `scripts/install_schedule.py`.

## AI prompt inventory

Prompts live with the feature that uses them. This is a catalogue of their purposes,
not a copy of prompt text.

| Source | Prompt task |
| --- | --- |
| `placecom/agents/profile_agent.py` | Extract structured profile facts from resume/one-pager; identify conflicts between the documents; suggest target roles based on profile evidence. |
| `placecom/agents/role_advisor.py` | Suggest realistic target titles while retaining relevant pre-MBA background; research real job titles using web search when enabled. |
| `placecom/agents/matcher.py` | Write concise factual explanations for why a ranked company suits a candidate. |
| `placecom/agents/resume_advisor.py` | Extract posting terms; advise on missing terms and honest resume tailoring for a specific job. |
| `placecom/agents/prep_agent.py` | Research a role/company/interview process when requested; turn the job and profile into a preparation brief, requirement assessment, study plan, questions and process stages. |
| `placecom/agents/contact_intake.py` | Extract facts and work history from a user-supplied contact profile. |
| `placecom/agents/casecomp_scout.py` | Search for competitions; extract structured competition records from search evidence; verify deadline/PPO-related claims against a page. |
| `placecom/agents/programme_scout.py` | Search for programmes; extract structured programme records; verify application/eligibility claims against a page. |
| `placecom/agents/news_agent.py` | Classify hiring-news headlines for relevance to MBA placement activity and produce short summaries/verdicts. |
| `placecom/cohort.py` | Suggest adjacent target-role options where a role title is crowded across the cohort. |
| `scripts/test_llm.py`, `scripts/test_step2.py` | Diagnostic-only sample prompts used to exercise structured and mock LLM output; not application feature prompts. |

Pure-Python matching, title checks, hiring counts, Unstop filtering and Adzuna
normalization do not use LLM prompts. `placecom/tools/llm.py` provides shared
redaction, structured-output validation, fallback, budgeting and web-search behavior.

## Command-line scripts

Scripts are manual/operator tools unless otherwise stated. Some ask for confirmation
before spending credits or modifying records. Commands may require live credentials;
review the script before running it against production data.

### Main workflows and data operations

| Script | Purpose |
| --- | --- |
| `scripts/run_student_pipeline.py` | Run the student graph for one student or the cohort; options control profile refresh, role suggestions, job fetching, top-N, and budget overrides. |
| `scripts/run_company_pipeline.py` | Run the company graph; options control discovery, listing fetch, baseline, student cap, and budget. |
| `scripts/run_hiring.py` | Seed tracked companies and run a hiring-count refresh; prints count coverage and failures. |
| `scripts/daily_run.py` | Daily hiring refresh wrapper with database run logging and file logging. |
| `scripts/run_casecomps.py` | Search/extract/verify case competitions under a hard budget. |
| `scripts/run_programmes.py` | Search/extract/verify off-campus programmes under a hard budget. |
| `scripts/run_programme_finder.py` | Find programme-style company job postings; accepts a maximum Crustdata-credit cap. |
| `scripts/run_news.py` | Collect and classify hiring news, with a batch limit. |
| `scripts/run_unstop.py` | Read Unstop business/case competitions without an LLM or Crustdata credits. |
| `scripts/run_adzuna.py` | Fetch cohort jobs from Adzuna using configured developer credentials. |
| `scripts/fetch_jobs.py` | Fetch postings for the current individual profile's top-ranked companies; prompts before spending. |
| `scripts/fetch_jobs_all.py` | Fetch listings for top-ranked companies across the cohort using cohort role terms; prompts before spending. |
| `scripts/find_alumni.py` | Find MDI alumni at the current profile's top companies; prompts before spending. |
| `scripts/import_students.py` | Build/import profiles for student folders under `data/students/`. |
| `scripts/build_profile.py` | Build an individual profile from two local documents and ask before saving. |
| `scripts/match.py` | Rank companies for the saved individual profile, show score components and explanations, and export the ranking CSV. |
| `scripts/resolve_companies.py` | Resolve company domains against Crustdata, with a credit cap and manual-review CSV output. |
| `scripts/setup_members.py` | Add committee members and import alumni as contacts. |
| `scripts/install_schedule.py` | Install/refresh or remove macOS launchd jobs. |
| `scripts/scheduled.py` | Scheduled-job dispatcher used by launchd; normally invoked by the installer, not directly. |
| `scripts/copy_database.py` | Copy database tables between URLs. `--replace` deletes target rows before copying; verify source/target carefully. |
| `scripts/reset_mock_db.py` | Copy the real/local database file to `data/placecom_mock.db`; this overwrites the mock copy. |
| `scripts/clean_listings.py` | Review stored listings whose titles do not match their recorded role term; optionally mark them mismatched. |
| `scripts/accept_top_matches.py` | Interactively accept top candidates for ambiguous company matches. |
| `scripts/check_titles.py` | Check title demand and domain demand; optionally suggest titles and save sufficiently supported ones. |

### Diagnostics, test helpers, and development utilities

| Script | Purpose |
| --- | --- |
| `scripts/check_cohort.py` | Save or compare all students' readiness results and measure repeated evaluation time. |
| `scripts/check_rankings.py` | Save or compare company/job rankings for all students and report timing. |
| `scripts/profile_ranking.py` | Profile ranking runtime for a selected student. |
| `scripts/page_times.py` | Summarize recorded Streamlit page timings; accepts `--today`. |
| `scripts/smoke_test.py` | Exercise representative live Crustdata identification/count calls and print call metadata. |
| `scripts/test_llm.py` | Exercise live text and structured LLM output and the phone/email redactor. |
| `scripts/test_step1.py` | Exercise budget accounting and activity logging with a deliberately small budget. |
| `scripts/test_step2.py` | Exercise mock profile/role/prep output and mock Crustdata behavior; requires `RUN_MODE=mock` and the mock DB. |
| `scripts/diagnose_20b.py` | Probe profile-extraction output under alternate 20b model settings. |
| `scripts/make_fixtures.py` | Generate mock answers from a real student's data; treat its inputs and outputs as sensitive. |
| `scripts/simulate_yesterday.py` | Mock-only helper that creates a simulated prior hiring snapshot for UI/logic testing. |
| `scripts/simulate_ranking_history.py` | Mock-only helper that creates simulated prior rankings for history/testing. |
| `scripts/preview_domain_modes.py` | Preview whether student target-title domains act as required filters or preferred signals. |
| `scripts/probe_group.py` | Inspect grouped Crustdata job-count response shape for tracked companies. |
| `scripts/probe_jobs.py` | Inspect an example Crustdata job-search response and credit usage. |
| `scripts/patch_jobs_page.py` | Legacy one-off text patch for the old `app/dashboard.py`; it does not target the current `app/main.py` UI and should not be treated as a current feature. |

There is no conventional `pytest` suite in the current repository inventory; the
scripts above are focused manual checks, fixtures, and operational diagnostics.

## Maintenance notes and constraints

- `docs/DECISIONS.md` is the authoritative place for agreed title/domain behavior and
  unresolved product decisions; update it when those rules change.
- Keep documented behavior aligned with `app/main.py` and `app/views/`. Files in
  `backup/` are historical, and `scripts/patch_jobs_page.py` is explicitly legacy.
- Keep secrets, private student documents, database exports, and logs out of Git and
  external LLM prompts. The codebase has local operational files that may contain
  personal data or provider responses.
- Use mock mode and a mock database for UI/logic checks where practical. Do not
  mistake mock outputs for live market data.
- Review run caps before enabling discovery, listing retrieval, or web search. Counts
  and saved rankings depend on the date and coverage of the available source data.
