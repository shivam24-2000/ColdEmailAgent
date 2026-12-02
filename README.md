# ColdEmailAgent

An autonomous, AI-driven cold outreach and job application lifecycle platform. ColdEmailAgent automates the end-to-end recruitment pipeline—from discovering recruiter and engineering leads, crafting hyper-personalized email pitches with Claude, staging drafts for human review, dispatching via Gmail API with human-like jitter, to monitoring replies and triggering smart follow-ups.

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
            │  (Hunter, Scraping│        │       │  (Drafting, Sending,│
            │   DNS / MX verify)│        │       │   Polling, Labels)  │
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

- **Lead & Contact Discovery**:
  - Multi-tier discovery engine combining **Hunter.io API**, custom **BeautifulSoup** web scraping on company team/about pages, and pattern-based email synthesis (`first.last@domain.com`, `first@domain.com`).
  - Real-time DNS MX record verification and SMTP mailbox checking to eliminate bounces before dispatch.
  - Fallback to the conventional `careers@<domain>` hiring inbox when nothing is published (domain must have MX records); if it bounces, `hr@<domain>` is queued automatically.

- **AI-Powered Cold Outreach Personalization**:
  - Deep personalization powered by **Anthropic Claude** (default: lightweight `claude-haiku-5-5` at low effort, ~$0.001 per draft).
  - Matches candidate background, resume details, availability, and portfolio links directly against target company technical challenges, open roles, and recent news.
  - Generates concise, engaging cold pitches with custom subject lines.

- **Human-in-the-Loop Review Dashboard**:
  - Interactive, modern React single-page application, protected by a dashboard password.
  - Review, edit, approve, or reject drafts prior to dispatching.
  - Scheduled bulk sending queue with progress polling and live application status funnel.

- **Native Gmail OAuth 2.0 Integration**:
  - Connects directly to personal Gmail via Google Cloud OAuth 2.0 Desktop app flow.
  - Dispatches emails from your authenticated inbox.
  - Creates dedicated labels (`ColdEmailer`) and maintains full email thread persistence (`gmail_thread_id`).

- **Automated Reply Classification & Event Tracking**:
  - Periodic polling of Gmail threads, driven by a cron "tick" endpoint (Vercel Cron / Supabase `pg_cron`).
  - LLM-powered reply classification categorizing incoming responses into:
    - `interview_request`
    - `recruiter_reply` / `interested`
    - `referral`
    - `more_information`
    - `out_of_office`
    - `rejection`

- **Smart Nudges & Ghosting Detection**:
  - Automated follow-up drafts generated after customizable business-day inactivity windows (Nudge 1, Nudge 2).
  - Automatically identifies dead opportunities and updates stage to `ghosted_dead`.

- **Enterprise-Grade Safety Guardrails**:
  - Hard daily send limits (`DAILY_SEND_CAP`).
  - Randomized sending delays (1–3 minute jitter) between bulk emails to protect domain sender reputation.
  - Hard budget caps on LLM spending with rolling accounting windows (`LLM_BUDGET_USD`).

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
   | `DATABASE_URL` | Supabase PostgreSQL URI (e.g. `postgresql://postgres:<PASSWORD>@db.<PROJECT_REF>.supabase.co:6543/postgres`) |
   | `ANTHROPIC_API_KEY` | Anthropic API key |
   | `OPENAI_MODEL` | Claude model for reply classification (default: `claude-haiku-5-5`; name kept for compatibility) |
   | `OPENAI_DRAFT_MODEL` | Claude model for drafting (default: `claude-haiku-5-5`) |
   | `LLM_BUDGET_USD` | Hard cap on Claude spend per budget window (`0` disables) |
   | `CANDIDATE_NAME` | Your full name |
   | `CANDIDATE_EMAIL` | Your sender email address |
   | `CANDIDATE_PHONE` | Your contact telephone |
   | `CANDIDATE_LINKS` | Markdown links to GitHub, LinkedIn, Portfolio |
   | `CANDIDATE_SCHOOL` | University / Institution |
   | `CANDIDATE_YEAR` | Graduation year or current standing |
   | `CANDIDATE_PRIOR` | Summary of previous work experience |
   | `CANDIDATE_AVAILABILITY` | Target employment start dates / term |
   | `GMAIL_CREDENTIALS_FILE` | Path to OAuth client JSON (`credentials.json`) |
   | `DAILY_SEND_CAP` | Maximum emails to dispatch in 24 hours (e.g. `100`) |
   | `REPLY_POLL_MINUTES` | Frequency of inbox polling for candidate threads (e.g. `15`) |
   | `DASHBOARD_PASSWORD` | Dashboard login password (required on Vercel; optional locally) |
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

### 4. Database Initialization

ColdEmailAgent utilizes SQLAlchemy to automatically initialize the schema on your Supabase PostgreSQL database on application startup. You can test your connection with:

```bash
python -c "from app.db import engine; conn = engine.connect(); print('Connected to database successfully!'); conn.close()"
```

---

### 5. Running the Application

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
- The dashboard API requires a login (`DASHBOARD_PASSWORD`, HttpOnly signed cookie); on Vercel it refuses all requests if no password is configured. The cron endpoint requires `CRON_SECRET`.
- ColdEmailAgent communicates with your Gmail account using official Google OAuth 2.0 with minimal required scopes (`gmail.modify`).
- Outbound emails are sent through an approval queue; automated staging never sends emails without your explicit authorization on the review dashboard.

---

## License

This project is open-source and available under the [MIT License](LICENSE).
