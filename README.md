# ColdEmailAgent

An AI-assisted cold outreach and job application pipeline. You give it a list of target companies; every weekday it finds a hiring contact at each one, has Claude draft a personalized email with your resume attached, and stages the drafts for your review. Approved emails go out from your own Gmail with human-like spacing, replies are tracked and classified, and silent applications get follow-up drafts. Nothing is ever sent without your approval.

---

## Architecture Overview

```
                      ┌──────────────────────────────────────┐
                      │          React 19 Dashboard          │
                      │  (Draft Review, Analytics, Metrics)  │
                      └──────────────────┬───────────────────┘
                                         │ REST API
                                         ▼
                      ┌──────────────────────────────────────┐
                      │          FastAPI Backend             │
                      │   (Routers, Cron tick, Validation)   │
                      └───────┬──────────┬───────────┬───────┘
                              │          │           │
            ┌─────────────────┴─┐        │       ┌───┴─────────────────┐
            │   Discovery &     │        │       │   Gmail OAuth 2.0   │
            │   Verification    │        │       │   Service           │
            │ (Scraping, Hunter,│        │       │  (Sending, Reply    │
            │ published inbox)  │        │       │   Polling, Labels)  │
            └───────────────────┘        │       └───┬─────────────────┘
                                         │           │
            ┌───────────────────┐        │           │
            │   Claude LLM      │        │           │
            │  Personalization  │◄───────┘           │
            │  & Classification │                    │
            └───────────────────┘                    │
                                                     ▼
                      ┌──────────────────────────────────────┐
                      │      Supabase PostgreSQL Database    │
                      │ (Companies, Contacts, Apps, Replies) │
                      └──────────────────────────────────────┘
```

---

## Key Features

- **Company Queue & Daily Outreach**:
  - Add target companies (name, domain, target role, priority) to a queue; on weekdays at `OUTREACH_HOUR` (UTC) the outreach job works through up to `OUTREACH_PER_DAY` of them: companies with a fitting live job first, then lowest priority number first.
  - For each company it finds a contact, drafts an email and stages it as **pending approval**. It never sends.

- **Contact Discovery** (a named recruiter first):
  0. **Prospeo** people search, when `PROSPEO_API_KEY` is set: a recruiter, talent-acquisition partner or engineering manager at the company (India-based first) with a Prospeo-verified email. Costs about 2 credits per contact found; when the daily request cap or monthly credits run out it is skipped until they reset.
  1. A named person's address published on the company's own pages (BeautifulSoup scraping of team/about/careers pages, respecting `robots.txt`).
  2. Names from the team page plus pattern-guessed addresses (`first.last@`, …), accepted only when a mailbox-level verifier confirms them.
  3. **Hunter.io** domain search, when `HUNTER_ENABLED=true` and a key is set.
  4. A hiring or general inbox published on the site (`careers@`, `talent@`, `info@`).
  5. Only when `GUESS_INBOXES=true`: an unpublished `careers@<domain>`, then `hr@<domain>` if it bounces. Off by default because about a quarter of these guesses bounced.

  A company where nobody is found doesn't use up one of the day's drafts. If the people search was out of credits, it's parked as `waiting` and retried when they renew.

  The free MX check proves a domain accepts mail, not that a mailbox exists; bounces are detected by the reply poller and never followed up.

- **Live Job Openings** (an hour before outreach):
  - Finds the job board each company links to from its site (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Workday) and keeps open backend/Java roles in India, or remote roles open to Asia or worldwide.
  - Reads each role's full description. Claude lists every requirement and marks it met, partly met or missing, quoting your resume; code checks the quotes and works out a 0-100 score. Each posting is read three times and the middle score counts. Missing a core skill, needing 2+ more years than `CANDIDATE_YEARS`, or not being full-time caps the score.
  - Only roles scoring `MIN_MATCH_SCORE` or more are used. The dashboard's **Job Matches** section and the draft review show the score and the reasons.
  - Companies with a matching role go to the front of the queue, best match first, and the email names the job and links to it.

- **Personalized Emails**:
  - Your background, the job, your links and the sign-off are fixed text filled in by the app, so every email is short (about 100-130 words) and accurate.
  - **Anthropic Claude** (default `claude-haiku-5-5`) writes one sentence on why your experience fits the company, based on its own website. The sentence is checked, and left out when it's too long, makes a claim it shouldn't, or the site gives nothing concrete.
  - Your resume PDF is attached to every outreach email; follow-ups reply in the same thread without re-attaching it.

- **Human-in-the-Loop Review Dashboard**:
  - React single-page app behind a password login, with logout.
  - Review, edit, approve or reject each draft, or **Approve all** to send the whole batch now or at a scheduled time.
  - Live funnel of every application's stage, bulk-send progress, and manual triggers for reply checks and the follow-up sweep.
  - Charts on the Active and Archived tabs: applications by status (click a status to filter the table), sent/closed per day, and how long in-flight emails have waited for a reply.
  - Sortable, filterable table columns (company, contact, stage, last activity, silence, action), with pagination.

- **Gmail Integration**:
  - OAuth 2.0 (Desktop app flow) with the `gmail.modify` scope; mail is sent from your own inbox.
  - Sent outreach is labelled `GhostWatch/Sent` and tracked by `gmail_thread_id`.

- **Reply Tracking & Classification**:
  - Every 15 minutes (`REPLY_POLL_MINUTES`) each open thread is checked for new messages.
  - Bounces and auto-replies are caught by rules; real replies are classified by Claude as `interview_request`, `recruiter_reply`, `rejection` or `other`. The application's stage updates automatically and never downgrades.

- **Follow-ups & Ghosting Detection** (daily sweep at 08:00 UTC):
  - After `NUDGE1_BUSINESS_DAYS` weekdays of silence, Claude drafts a short follow-up; a second one after `NUDGE2_BUSINESS_DAYS` (`0` disables it). Both wait for approval.
  - After `NUDGE_DEAD_BUSINESS_DAYS` the application is marked `ghosted_dead` and follow-ups stop. Any reply stops the sequence.
  - After `SECOND_CONTACT_BUSINESS_DAYS` weekdays of silence (or a bounce), a draft to a second person is staged if one is stored in `backup_contacts`. Follow-ups to the first person then stop.

- **Safety Guardrails**:
  - Approval gate: one code path sends mail, and only for drafts you approved.
  - Daily send cap (`DAILY_SEND_CAP`) and 1–3 minute randomized gaps between bulk sends.
  - Duplicate guard: a cold email is never sent twice to the same address.
  - Hard cap on Claude spend per rolling window (`LLM_BUDGET_USD`).

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Backend** | Python 3.12+, FastAPI, SQLAlchemy 2.0, Pydantic v2, BeautifulSoup4, HTTPX |
| **Database** | PostgreSQL hosted on Supabase (Transaction Pooler on port 6543) |
| **AI / LLM** | Anthropic Claude Messages API (`claude-haiku-5-5` by default) |
| **Scheduling** | `/api/cron/tick` endpoint called by Supabase `pg_cron` + `pg_net` (every minute) and Vercel Cron; a 60s APScheduler loop locally |
| **Email & Auth** | Google Gmail API (OAuth 2.0 Desktop Client), `google-auth-oauthlib`, `dnspython` |
| **Frontend** | React 19, Vite, Modern CSS, Oxlint |
| **Deployment** | Vercel (static dashboard + Python serverless function); alternatively systemd on a VPS behind Cloudflare Tunnel |

---

## Project Structure

```
ColdEmailAgent/
├── api/
│   └── index.py                # Vercel serverless entrypoint (wraps the FastAPI app)
├── backend/
│   ├── app/
│   │   ├── auth.py             # Dashboard password login + CRON_SECRET check
│   │   ├── config.py           # Pydantic environment settings
│   │   ├── db.py               # SQLAlchemy engine/session; lazy table creation
│   │   ├── jobs.py             # Job bodies (reply polling, ghosting, daily outreach)
│   │   ├── scheduler.py        # Cron tick: decides which jobs are due and runs them
│   │   ├── main.py             # FastAPI entrypoint, middleware, /api/cron/tick
│   │   ├── models.py           # Database models (Company, Contact, Application, Drafts, app state, resumes)
│   │   ├── schemas.py          # Pydantic schemas for request/response validation
│   │   ├── routers/            # API endpoints (dashboard, drafts, companies, gmail, jobs)
│   │   └── services/           # Core business logic (discovery, LLM, personalize, gmail)
│   ├── scripts/
│   │   └── prepare_vercel.py   # Creates tables, uploads resumes, imports local state to the DB
│   ├── evals/                  # LLM reply classification benchmarks & test cases
│   ├── .env.example            # Environment configuration template
│   ├── requirements.txt        # Python backend dependencies
│   ├── auth_gmail.py           # Interactive Gmail OAuth token generator
│   └── test_gmail.py           # End-to-end Gmail connection & label verification script
├── frontend/
│   ├── src/
│   │   ├── App.jsx             # Main dashboard, metrics funnel, and bulk send control
│   │   ├── DraftReview.jsx     # Inline draft editor, subject/body approval modal
│   │   ├── AddContact.jsx      # Manual contact insertion and discovery trigger
│   │   ├── AuthGate.jsx        # Password screen shown until the session cookie is valid
│   │   └── api.js              # Fetch client communicating with FastAPI
│   ├── package.json            # Node.js dependencies (React 19, Vite)
│   └── vite.config.js          # Vite build and proxy configuration
├── deploy/
│   ├── applier.service         # Systemd unit configuration
│   ├── provision.sh            # Server setup script (Python, swapfile, cloudflared)
│   ├── push.sh                 # Deployment rsync script
│   ├── README.md               # Alternative deployment guide (AWS Lightsail + Cloudflare)
│   └── VERCEL.md               # Vercel deployment guide
├── vercel.json                 # Vercel build, function, rewrite and cron config
├── requirements.txt            # Python dependencies for the Vercel function
└── README.md
```

---

## Prerequisites

- **Python 3.12+**
- **Node.js 18+** & `npm`
- **Supabase Account** (PostgreSQL database instance)
- **Anthropic API Key** with credit (a Claude subscription does not cover API usage)
- **Google Cloud Console Project** with Gmail API enabled (OAuth 2.0 Desktop client credentials)
- *(Optional)* **Hunter.io API Key** for company lead discovery

---

## Getting Started

### 1. Clone the Repository

```bash
git clone https://github.com/shivam24-2000/ColdEmailAgent.git
cd ColdEmailAgent
```

---

### 2. Backend Setup

1. **Create and activate a virtual environment:**

   ```bash
   cd backend
   python3 -m venv venv
   source venv/bin/activate
   ```

2. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables:**

   Copy the template and fill in your keys:

   ```bash
   cp .env.example .env
   ```

   Key configuration parameters in `.env`:

   | Variable | Description |
   |---|---|
   | `DATABASE_URL` | Supabase PostgreSQL URI. Locally the direct host works; on Vercel use the pooler (`postgresql://postgres.<REF>:<PASSWORD>@aws-…pooler.supabase.com:6543/postgres`) |
   | `ANTHROPIC_API_KEY` | Anthropic API key |
   | `OPENAI_MODEL` | Claude model for reply classification (default: `claude-haiku-5-5`; name kept for compatibility) |
   | `OPENAI_DRAFT_MODEL` | Claude model for drafting (default: `claude-haiku-5-5`) |
   | `LLM_BUDGET_USD` | Hard cap on Claude spend per budget window (`0` disables) |
   | `CANDIDATE_NAME` | Your full name |
   | `CANDIDATE_EMAIL` | Your sender email address |
   | `CANDIDATE_PHONE` | Your contact telephone |
   | `CANDIDATE_LINKS` | LinkedIn, GitHub and portfolio links, as one line |
   | `CANDIDATE_SCHOOL` | University / Institution |
   | `CANDIDATE_YEAR` | Graduation year or current standing |
   | `CANDIDATE_PRIOR` | Summary of previous work experience |
   | `CANDIDATE_AVAILABILITY` | Target employment start dates / term |
   | `GMAIL_CREDENTIALS_FILE` | Path to OAuth client JSON (`credentials.json`) |
   | `DAILY_SEND_CAP` | Maximum emails to dispatch in 24 hours (e.g. `100`) |
   | `REPLY_POLL_MINUTES` | Frequency of inbox polling for candidate threads (e.g. `15`) |
   | `OUTREACH_ENABLED` | `true` to run the daily outreach job (weekdays only) |
   | `OUTREACH_PER_DAY` | Companies drafted per weekday (start around 15 to protect your Gmail reputation) |
   | `GUESS_INBOXES` | Email unpublished `careers@`/`hr@` addresses when nobody else is found (default `false`) |
   | `SECOND_CONTACT_BUSINESS_DAYS` / `SECOND_CONTACTS_PER_DAY` | When to draft to a second person at a silent company (default `7`; `0` disables) and how many a day (default `5`) |
   | `MIN_MATCH_SCORE` / `CANDIDATE_YEARS` | Lowest resume match (0-100) for a job to be used in an email (default `60`) and your years of experience (default `3`) |
   | `GUESSED_RETRIES_PER_DAY` | With `GUESS_INBOXES=true`: after a guessed `careers@` bounces, at most this many `hr@` retries are drafted per day (default 2; the rest wait for later days; `0` disables the retry) |
   | `OUTREACH_HOUR` | UTC hour the daily outreach starts (`3` = 08:30 IST) |
   | `NUDGE1_BUSINESS_DAYS` | Weekdays of silence before the first follow-up draft (e.g. `5`) |
   | `NUDGE2_BUSINESS_DAYS` | Weekdays before the second follow-up (`0` disables) |
   | `NUDGE_DEAD_BUSINESS_DAYS` | Weekdays before an application is marked `ghosted_dead` |
   | `PROSPEO_API_KEY` / `PROSPEO_ENABLED` | Prospeo recruiter search, tried first for every company (free plan: 100 credits/month, 50 requests/day) |
   | `HUNTER_ENABLED` / `HUNTER_API_KEY` | Optional Hunter.io contact search |
   | `DASHBOARD_PASSWORD` | Dashboard login password (required on Vercel; optional locally) |
   | `SESSION_SECRET` | Signs login cookies; change it to sign out every session |
   | `SESSION_IDLE_MINUTES` | Sign out after this many idle minutes (default `10`; a warning shows one minute before) |
   | `CRON_SECRET` | Bearer token required by `/api/cron/tick` |
   | `GMAIL_TOKEN_JSON` | Contents of `token.json` (Vercel only, where no browser/disk is available) |

---

### 3. Google Gmail OAuth 2.0 Authorization

1. Open the [Google Cloud Console](https://console.cloud.google.com/).
2. Create a project and enable the **Gmail API**.
3. Configure the **OAuth Consent Screen**:
   - Set User Type to **External**.
   - Add scope: `https://www.googleapis.com/auth/gmail.modify`.
   - Add your Gmail address to **Test users**.
4. Create Credentials:
   - Select **Create Credentials** → **OAuth client ID**.
   - Choose Application Type: **Desktop app**.
   - Download the JSON file, rename it to `credentials.json`, and place it in the `backend/` directory.
5. Authorize and generate token:

   ```bash
   python auth_gmail.py
   ```

   This opens your browser to authorize the application. Once approved, `token.json` is saved in `backend/`. Close any older sign-in tabs first, or the callback can fail with a "state mismatch" error.

   > While the OAuth app is in **Testing** mode, Google expires the refresh token after 7 days. Re-run `auth_gmail.py` (and update `GMAIL_TOKEN_JSON` on Vercel) when Gmail shows as disconnected, or publish the app to **Production** in Google Auth Platform → Audience.

---

### 4. Add Your Resume

Put your resume in `assets/` as `resume_<variant>.pdf` (e.g. `resume_backend_engineer.pdf`; the default variant is `software_engineer`). Each queued company can name the variant to attach. For a Vercel deployment, upload the PDFs to the database (the serverless function has no `assets/` folder):

```bash
cd backend && ./venv/bin/python -m scripts.prepare_vercel
```

Emails attach it as `<CANDIDATE_NAME>_Resume.pdf`. Keep `CANDIDATE_*` settings consistent with the resume; Claude may only use facts from the resume.

---

### 5. Database Initialization

ColdEmailAgent utilizes SQLAlchemy to automatically initialize the schema on your Supabase PostgreSQL database on application startup. You can test your connection with:

```bash
python -c "from app.db import engine; conn = engine.connect(); print('Connected to database successfully!'); conn.close()"
```

---

### 6. Running the Application

#### Start the FastAPI Backend

```bash
cd backend
source venv/bin/activate
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Locally, a background loop calls the same scheduler tick every 60 seconds (reply polling, ghosting sweep, outreach, bulk sends). If `DASHBOARD_PASSWORD` is unset the API is open locally.

Interactive API documentation will be available at:
- **Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **ReDoc**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)

#### Start the React Frontend

In a separate terminal window:

```bash
cd frontend
npm install
npm run dev
```

The frontend dashboard will be available at: [http://localhost:5173](http://localhost:5173).

---

## Using the Pipeline

1. **Queue companies.** POST a list to `/api/queue/bulk` (while logged in), for example:

   ```json
   {"targets": [
     {"name": "Razorpay", "domain": "razorpay.com", "target_role": "Backend Engineer", "resume_variant": "backend_engineer", "priority": 10}
   ]}
   ```

   Companies with a fitting live job are drafted first, then lower `priority` numbers. `GET /api/queue` shows what's next. For a contact you found yourself (e.g. on LinkedIn), use **Add Contact** in the dashboard, which drafts immediately.
2. **Review drafts** on the dashboard each morning after the outreach run; edit, reject or approve.
3. **Send.** Approve one draft to send it now, or **Approve all** to send the batch 1–3 minutes apart (optionally scheduled).
4. **Track.** Replies, bounces and follow-up drafts appear on the dashboard automatically.

---

## Testing & Quality Assurance

- **Gmail Integration Test**:
  ```bash
  python backend/test_gmail.py
  ```
  Verifies OAuth tokens, mailbox profile retrieval, and Gmail label creation.

- **Reply Classifier Benchmark Suite**:
  ```bash
  python backend/evals/run_classifier_eval.py
  ```
  Runs evaluation cases against `backend/evals/reply_classifier_cases.json` to verify LLM accuracy across various recruiter reply scenarios.

---

## Production Deployment

### Vercel (recommended)

The dashboard is served from Vercel's CDN and the FastAPI backend runs as a single Python function (`api/index.py`). There is no long-running process, so:

- Scheduled work runs through `/api/cron/tick`, which runs whatever is due: one bulk-send step (keeping the 1–3 minute gaps), reply polling, the ghosting sweep, and daily outreach split into chunks that fit the function time limit.
- A Supabase `pg_cron` job calls the tick every minute; `vercel.json` adds two daily Vercel Cron calls (the Hobby plan limit).
- State that used to live in local JSON files (LLM spend, quota flags, job history, bulk-send progress) is stored in the `app_state` table, and resume PDFs in `resume_files`.
- Gmail credentials come from the `GMAIL_TOKEN_JSON` environment variable.
- Vercel has no IPv6, so `DATABASE_URL` must use Supabase's **pooler** host (`aws-…pooler.supabase.com:6543`), not `db.<ref>.supabase.co`.

Quick start:

```bash
cd backend && ./venv/bin/python -m scripts.prepare_vercel   # tables, resumes, state (uses DATABASE_URL)
cd .. && npx vercel link && npx vercel deploy --prod
```

See [deploy/VERCEL.md](deploy/VERCEL.md) for environment variables and the `pg_cron` setup.

### VPS (alternative)

The original setup runs on an Ubuntu VPS (e.g. AWS Lightsail) with **systemd** and **Cloudflare Tunnel**, with Cloudflare Access in front of the dashboard. See [deploy/README.md](deploy/README.md).

---

## Security & Privacy Notice

- Never commit your `.env`, `credentials.json`, or `token.json` files. These are excluded in `.gitignore`, and `.vercelignore` keeps them out of Vercel uploads (secrets go in Vercel environment variables).
- The dashboard API requires a login (`DASHBOARD_PASSWORD`, HttpOnly signed cookie); on Vercel it refuses all requests if no password is configured. Sessions expire after `SESSION_IDLE_MINUTES` of inactivity (default 10), with an on-screen warning a minute before. The cron endpoint requires `CRON_SECRET`.
- ColdEmailAgent communicates with your Gmail account using official Google OAuth 2.0 with minimal required scopes (`gmail.modify`).
- Outbound emails are sent through an approval queue; automated staging never sends emails without your explicit authorization on the review dashboard.

---

## License

No license file is included yet; all rights reserved by the author unless one is added.
