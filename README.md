# JobPilot

**A local-first job search copilot that is honest about what you can really apply for.**
It discovers entry-level software jobs at product companies, tells you whether you could realistically be hired (and quotes the posting to prove it), builds a tailored resume from experience you have confirmed, and tracks every application from your email, **while you stay in control of every submission.**

![Today: the next step, your pipeline, best matches and resume evidence](docs/screenshots/01-today.png)

> **What it will never do:** submit an application for you, send an email or recruiter message for you, invent a skill, employer, number or qualification, or bypass a CAPTCHA, login or anti-bot control. A job marked `ready_to_apply` is *not* applied; only your own confirmation (or the employer's confirmation email) records an application as applied.

## Try it in one click, with no personal data

Double-click **`Start JobPilot Demo.bat`**. It builds an invented demo (six made-up companies, ten jobs, a made-up resume and applications at every stage) in its own database and data folder at http://127.0.0.1:8001. It cannot read or change your real data, and it shows a "Demo mode" banner so nothing is mistaken for real.

| Can I really apply? | Applications |
|---|---|
| ![A job the posting rules out, with the quoted reasons](docs/screenshots/02-can-i-really-apply.png) | ![Applications by stage, with a follow-up reminder](docs/screenshots/03-applications.png) |

## What makes it different

1. **It will not invent your resume.** Every line of a tailored resume is text from a statement you confirmed; a fail-closed check blocks the document if anything else slips in. Tailoring reorders and selects, never embellishes.
2. **"Can I really apply?"** Reads a posting's hard requirements (years, "N years of experience in X" that your evidence never mentions, clearance or citizenship rules, required languages, Master's/PhD, on-site location) and answers *good fit / a stretch / unlikely* with the posting's own wording quoted, so each reason can be checked. Pure deterministic rules; no AI guesses.
3. **Discovery you do not have to feed.** 120 companies registered (98 with a readable source: Greenhouse, Lever, Ashby, SmartRecruiters, Workday, Oracle HCM, Amazon, Atlassian) plus seven remote boards, refreshed daily by a scheduled task. Most companies carry a likely pay range, shown as a label and a sort option, never a filter. A job a feed stops listing is checked before it is marked closed, so a flaky feed cannot hide real jobs.
4. **Email keeps the tracker true.** A read-only Gmail link recognises confirmations, assessments, interviews and rejections, matches them to the right job (including by job ID), and finds applications you made elsewhere (LinkedIn, company sites). It never sends or deletes mail.
5. **It says what it does not know.** Jobs that do not state their experience requirement wait for your decision instead of being guessed; "Needs your review" exists for exactly that.

## How it fits together

```mermaid
flowchart LR
    subgraph Sources
      A[Company career pages<br/>Greenhouse, Lever, Workday, ...]
      B[Remote job boards]
      C[Gmail, read-only]
    end
    A & B --> D[Collectors and sync<br/>dedupe, versioning, closure checks]
    D --> E[(SQLite)]
    E --> F[Eligibility rules<br/>and explainable match score]
    F --> G[FastAPI]
    C --> H[Email classifier<br/>and application matcher] --> E
    I[Resume evidence store<br/>statements you confirmed] --> J[Tailoring and fabrication check]
    J --> G
    G --> K[React + Tailwind UI]
    G --> L[Chrome extension<br/>fills fields, never submits]
```

**Stack:** Python 3.12+, FastAPI, SQLAlchemy + SQLite, React 19, TypeScript, Vite, Tailwind CSS 4, Motion and [Aceternity UI](https://ui.aceternity.com) components, a Manifest V3 Chrome extension, optional local Ollama, Windows Task Scheduler for the daily update. Docker files are included for hosted use. The look and the interface rules are written down in [DESIGN.md](DESIGN.md).

## Engineering notes

- **Tests:** 60+ offline suites (`python -m scripts.run_offline_tests`), run against a temporary copy of the database so they cannot touch your data, including one test that drives the whole workflow end to end (job found, listed, tracked, resume tailored, confirmation email, interview, rejection). CI runs them, plus type-check, lint and build for the frontend.
- **Measured, not assumed:** on the local server with real data, Lighthouse performance is 95 (desktop) and 91 (mobile) on Today and 94 and 90 on Jobs, with accessibility, best practices and SEO at 100. Real-user speed and other test sites have not been measured.
- **Failure modes are designed for:** a feed that goes quiet never closes a job on its own; a rate-limited run retries; a dropped network is waited out; an expired Google sign-in shows a reconnect banner instead of silently stopping.
- **Privacy:** one user, one machine. Personal data (resume, tokens, database) lives in git-ignored paths, and demo mode redirects every personal path to a separate folder.

## Honest limits

- Built for one person on one Windows PC; it is not a multi-user service.
- Some large companies (for example Microsoft, Apple, Meta) publish no readable job feed; use **Add a job by link** for those. LinkedIn, Naukri and Wellfound cannot be searched automatically.
- The browser extension fills clearly labelled text fields; drop-down widgets, country/city pickers and company-specific questions are left to you.
- The Gmail sign-in expires weekly while the Google app is in testing mode.
- See [PROJECT_STATUS.md](PROJECT_STATUS.md) for what has and has not been verified, session by session.

## Start JobPilot (every day)

**Double-click `Start JobPilot.bat`** in the project folder. It opens JobPilot in your browser at http://127.0.0.1:8000. Leave its window open while you use it; close the window to stop. The first start builds the web page (about a minute). Tip: right-click the file, then Send to, then Desktop (create shortcut), to start it from your desktop.

**Start it automatically when you sign in to Windows (optional).** Run this once in PowerShell from the project folder; JobPilot then starts hidden at every sign-in, so http://127.0.0.1:8000 is always there and no window can be closed by mistake:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_autostart.ps1
```

Undo it with `-Remove` on the same command. To stop JobPilot for now: `Stop-ScheduledTask -TaskName "JobPilot start at sign-in"`. Its messages go to `data\jobpilot_server.log`. Double-clicking `Start JobPilot.bat` while it runs just opens the browser. After you change the code, stop and start the task so the change loads.

The first screen, **Today**, shows the one thing to do next, your application pipeline, your best matches and how much of your resume is confirmed. Press **Ctrl+K** anywhere to jump to a screen, an application or a job search.

## First-time setup and development (Windows PowerShell)

```powershell
cd path\to\jobpilot
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173 (this development server reloads as you edit the screens; normal use is the double-click start above). Full instructions, including Ollama, Gmail and the browser extension, are in [docs/INSTALLATION.md](docs/INSTALLATION.md).

## Bringing in jobs

```powershell
# Back up first, then sync every verified, active company source into your database.
.\venv\Scripts\python.exe -m scripts.backup_database
.\venv\Scripts\python.exe -m scripts.sync_target_companies --mode full --concurrency 3

# See what a source would return without writing anything:
.\venv\Scripts\python.exe -m scripts.sync_target_companies --dry-run --only databricks
```

Jobs that pass every rule are written; ones with something unclear (often no stated years of experience) are written too but wait in the **Needs your review** tab until you accept or dismiss them.

## Daily use

1. **Update jobs:** press **Update jobs now** on the Jobs screen (backs up the database first, reads every company page and the remote job boards, closes jobs that were taken down). To do it automatically every morning, run once: `powershell -ExecutionPolicy Bypass -File scripts\register_daily_update.ps1` (add `-At 07:30` for another time, `-Remove` to undo). The scheduled run is the same update as the button, is skipped if one is already running, and keeps its history in `data\daily_update.log`. It runs only while you are logged in; a run missed while the PC was off starts when it is next available.
2. **Confirm your resume:** after you change the PDF in `data/master_resume`, run `.\venv\Scripts\python.exe -m scripts.build_master_resume_store`, then confirm the statements in the panel at the top of the Resume screen. Tailored resumes use only confirmed statements.
3. **Find, tailor, apply:** **Jobs** (filter by company, "Only new"), **Track**, **Tailor resume**, apply on the employer's own site. Gmail marks it Applied when the confirmation email arrives (or press Confirm in the extension). JobPilot never submits anything.
4. **A job from a company with no public list:** open its page and press **Save this job** in the browser extension, or paste the link under **Add a job by link**.
5. **Gmail:** the app reads new mail by itself while it is open. Track a job, apply on the company site, and the confirmation email marks it Applied; clear interview, assessment, offer or rejection emails move it on. Everything automatic is listed under Approved (switch it off on the Inbox screen). Confirmations for jobs you do not track appear as suggestions you can add. If some applications go to another address, press **Add another Gmail** on the Inbox screen; up to five accounts are read, each with its own read-only sign-in.
6. **Remote jobs:** the Remote tab is filled from Remotive, Remote OK, Himalayas, We Work Remotely, Y Combinator's public jobs pages, Jobicy and Working Nomads. Wellfound cannot be used (login wall and no scraping allowed).

## Testing

```powershell
.\venv\Scripts\python.exe -m scripts.run_offline_tests
cd frontend; npm run lint; npm test; npm run build
```

To check the match score against your own judgement, run `python -m scripts.label_jobs`, mark each job `apply`, `stretch` or `no` in `data/job_labels.csv`, then run `python -m scripts.evaluate_ranking`.

`run_offline_tests` runs every offline test against a **temporary copy** of your database, so it cannot change your data. Tests that need live career sites, a running Ollama or your personal resume are skipped and listed; they are not counted as passes.

## Documentation

| Document | Contents |
|---|---|
| [docs/INSTALLATION.md](docs/INSTALLATION.md) | Setup on Windows: backend, frontend, Ollama, Gmail, extension |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | Every environment variable |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Modules, data flow and tables |
| [docs/API.md](docs/API.md) | Every endpoint (generated from the code) |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker, API token, reverse proxy, backups, scheduling |
| [docs/SECURITY_CHECKLIST.md](docs/SECURITY_CHECKLIST.md) | Security and privacy checklist |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Common problems and fixes |
| [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) | What to verify before relying on a release |
| [docs/CLEANUP_PROPOSAL.md](docs/CLEANUP_PROPOSAL.md) | Stale files you may want to remove |
| [PROJECT_STATUS.md](PROJECT_STATUS.md) / [ROADMAP.md](ROADMAP.md) | Verified status and what is next |

## Secrets and personal data

Never commit or share `.env`, `credentials/`, `tokens/`, Gmail OAuth files, personal resumes, generated documents, `jobpilot.db`, `backups/`, `venv/`, `node_modules/` or `.git/`. All of these are git-ignored; `.env.example` documents every setting with placeholders only.
