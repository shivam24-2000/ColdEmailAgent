# Deploying to Vercel

The React dashboard is served by Vercel's CDN; the FastAPI backend runs as one
Python function (`api/index.py`, 300s limit). There's no long-running scheduler:
`/api/cron/tick` runs whatever is due (one bulk-send step, reply polling,
ghosting sweep, daily outreach in chunks). State that used to live in JSON files
is in the `app_state` table, and resume PDFs are in `resume_files`.

## One-time setup

1. **Database** — use Supabase's pooler connection string (Vercel has no IPv6, so
   `db.<ref>.supabase.co` won't work): Supabase → Connect → *Transaction pooler*.
2. **Prep the DB** from `backend/` with that `DATABASE_URL`:
   `./venv/bin/python -m scripts.prepare_vercel` (creates tables, uploads
   `assets/resume_*.pdf`, imports the LLM spend ledger and quota state).
3. **Env vars** in the Vercel project: everything in `backend/.env`, plus
   `DASHBOARD_PASSWORD`, `CRON_SECRET`, and `GMAIL_TOKEN_JSON` (contents of
   `backend/token.json`). Publish the Google OAuth app to Production, or the
   refresh token expires after 7 days.
4. `npx vercel deploy --prod` from the repo root.

Note: to change an existing environment variable, edit it in the Vercel dashboard
(Settings → Environment Variables) or run `vercel env rm` yourself; then redeploy.

## Cron cadence

`vercel.json` schedules the tick at 03:05 UTC on weekdays and 08:05 UTC daily,
which is all the Hobby plan allows. For reply polling every 15 min and spaced
bulk sends without the dashboard open, call the tick every minute — on Vercel
Pro change the cron to `* * * * *`, or use Supabase `pg_cron` + `pg_net`:

```sql
select cron.schedule('applier-tick', '* * * * *', $$
  select net.http_get(
    url := 'https://<your-app>.vercel.app/api/cron/tick',
    headers := jsonb_build_object('Authorization', 'Bearer <CRON_SECRET>')
  );
$$);
```

While the dashboard is open, its progress polling also advances bulk sends.
