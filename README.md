# Career Factum

Job, admit card, result, answer key and notice board. Three pieces:

- **Supabase** (Postgres) holds the posts.
- **GitHub Actions** runs `scraper.py` every hour and writes new posts to Supabase.
- **Flask** (`app.py`) reads from Supabase and serves the site. Host it on Render, Vercel, or similar.

> Development data: the seed CSV and the scraper both use a third-party site. Before going public, point `scraper.py` at official recruiting-body sources and remove `seed/`.

## 1. Supabase setup (once)

1. Create a project at supabase.com (free tier).
2. Open **SQL Editor**, paste the contents of `schema.sql`, and run it.
3. Go to **Project Settings > API** and copy the **Project URL** and the **service_role** key.
   The service_role key bypasses row-level security. Keep it secret; never put it in the browser or in the repo.

## 2. Run locally

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

export SUPABASE_URL="https://YOUR-PROJECT.supabase.co"
export SUPABASE_SERVICE_KEY="your-service-role-key"

python3 seed.py seed/sarkariresult_listings.csv   # dev only; run once on an empty table
python3 fetch_details.py --open-only --limit 200   # optional: fill post details
python3 app.py                                    # http://127.0.0.1:5000
```

Admin panel: `http://127.0.0.1:5000/admin/login`. The default password is `admin-dev`. Change it before deploying.

## 3. Hourly scraper (GitHub Actions)

1. Push this folder to a GitHub repository.
2. In the repo, go to **Settings > Secrets and variables > Actions** and add:
   - `SUPABASE_URL`
   - `SUPABASE_SERVICE_KEY`
3. The workflow in `.github/workflows/scrape.yml` runs at the top of every hour. To test it now, open the **Actions** tab, choose **scrape-hourly**, and click **Run workflow**.

To run the scraper by hand: `python3 scraper.py --dry-run` lists new posts without writing. `python3 scraper.py` saves them.

GitHub can delay scheduled runs at busy times, and it pauses scheduled workflows in repos with no activity for 60 days.

## 4. Deploy the web app

Set these environment variables on the host:

| Variable | Purpose |
|---|---|
| `SUPABASE_URL` | Project URL |
| `SUPABASE_SERVICE_KEY` | service_role key |
| `CAREER_FACTUM_SECRET` | Flask session secret. Use a long random string. |
| `CAREER_FACTUM_ADMIN_PASSWORD` | Admin password |

Start command: `gunicorn app:app`

## Files

| File | What it does |
|---|---|
| `app.py` | Flask routes (public pages, JSON API, admin) |
| `db.py` | All Supabase reads and writes |
| `scraper.py` | Hourly job: find new listing links, fetch each post, save |
| `fetch_details.py` | Parses a post page into fields and links; can backfill old posts |
| `seed.py` | Loads the dev CSV once |
| `schema.sql` | Table, indexes and row-level security policy |
| `.github/workflows/scrape.yml` | The hourly schedule |
| `templates/` | HTML pages |
