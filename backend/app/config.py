from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str = ""
    openai_model: str = "claude-haiku-5-5"        # reply classification
    openai_draft_model: str = "claude-haiku-5-5"  # outreach drafting
    openai_draft_reasoning_effort: str = "low"  # Claude effort level for drafting
    # Hard cap on OpenAI spend per budget window. Every call is priced from its
    # reported token usage; once the window's total reaches the cap, further
    # calls raise BudgetExceeded instead of reaching OpenAI. 0 disables the cap.
    llm_budget_usd: float = 5.0
    llm_budget_start: str = "2026-10-05"  # first window's start date (UTC)
    llm_budget_days: int = 42             # window length; rolls over after this
    hunter_api_key: str = ""
    # Off = discovery and verification never call Hunter, even with a key set.
    hunter_enabled: bool = True
    # Prospeo is tried first for every company: a named recruiter + verified email.
    prospeo_api_key: str = ""
    prospeo_enabled: bool = True
    # Role-specific resume variants live at {resume_dir}/resume_{variant}.pdf
    # (e.g. resume_ai_engineer.pdf). Applications carry the variant to attach;
    # anything unset falls back to resume_default_variant.
    resume_dir: str = "../assets"
    resume_default_variant: str = "software_engineer"

    # Candidate identity injected into the drafting prompt. Personal details are
    # intentionally NOT hardcoded here — set them in .env (gitignored) so they
    # never land in version control. See .env.example.
    candidate_name: str = ""
    candidate_email: str = ""
    candidate_phone: str = ""
    candidate_links: str = ""
    candidate_school: str = ""
    candidate_year: str = ""
    candidate_prior: str = ""
    candidate_availability: str = ""
    candidate_years: int = 3  # professional experience, compared with each job's minimum
    # Jobs scoring below this against the resume (0-100) aren't written about.
    min_match_score: int = 60
    email_verify_provider: str = "hunter"
    email_verify_api_key: str = ""
    gmail_credentials_file: str = "credentials.json"
    daily_send_cap: int = 20
    reply_poll_minutes: int = 15
    nudge1_business_days: int = 10
    nudge2_business_days: int = 20  # 0 disables the second nudge
    # Business days after which a still-silent application is marked ghosted_dead.
    # Kept past nudge2 so the second nudge has time to land.
    nudge_dead_business_days: int = 30
    ghost_check_hour: int = 8  # daily ghosting sweep, UTC hour

    # Daily outreach routine: works through the company queue on weekdays,
    # staging drafts for approval. It NEVER sends — approval is still required.
    # The role every draft asks about unless a company names a specific one.
    # The candidate is an experienced engineer seeking full-time roles only.
    default_target_role: str = "Full-time Backend Software Engineer"
    outreach_enabled: bool = False
    outreach_per_day: int = 2
    # After careers@ bounces, at most this many hr@ retries are drafted per day;
    # the rest wait in the queue for later days. Guessed hr@ bounces ~35% of the
    # time, so this keeps one day's bounces from piling up. 0 disables the retry.
    guessed_retries_per_day: int = 2
    # Email careers@/hr@ at companies that don't publish them? Off by default:
    # 27% of the guesses bounced and none led to an interview.
    guess_inboxes: bool = False
    # Weekdays of silence before a second person at the company is drafted to
    # (0 disables), and how many such drafts a day may add.
    second_contact_business_days: int = 7
    second_contacts_per_day: int = 5
    outreach_hour: int = 3  # UTC (03:00 UTC = 08:30 IST)
    database_url: str = ""  # loaded from DATABASE_URL in .env (Supabase PostgreSQL URI)


settings = Settings()
