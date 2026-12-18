# SQL Arena Deployment Guide (GitHub + Render + Neon)

This guide covers deploying **SQL Arena** to a public HTTPS URL using free-tier hosting (**GitHub** for source control, **Render** for Django web hosting, and **Neon** for persistent PostgreSQL storage).

---

## 1. Deployment Files Overview

| File | Purpose |
|---|---|
| `requirements.txt` | Python package dependencies (`Django`, `psycopg[binary]`, `gunicorn`, `whitenoise`, `dj-database-url`, `openpyxl`, `python-dotenv`). |
| `Procfile` | Production Gunicorn process definition (`web: gunicorn config.wsgi:application ...`). |
| `build.sh` | Render build script: installs dependencies, collects static files, runs migrations, and bootstraps an initial admin if configured. |
| `render.yaml` | Render Blueprint defining the free Python web service, `/healthz/` check, and environment variable schema. |
| `config/settings/prod.py` | Production Django settings (`DEBUG=False`, HTTPS redirect, secure cookies, HSTS, automatic `RENDER_EXTERNAL_HOSTNAME` host/CSRF support). |
| `.env.example` | Reference list of all required environment variables. |

---

## 2. Step 1 — Push Source Code to GitHub

Ensure `.env`, `.venv/`, `db.sqlite3`, and `staticfiles/` are excluded (already listed in `.gitignore`), then commit and push:

```bash
git init
git add .
git commit -m "Initial SQL Arena release"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

---

## 3. Step 2 — Provision Persistent PostgreSQL Databases on Neon

Never store production data on Render's ephemeral local filesystem or SQLite. Create two isolated databases on [Neon](https://neon.tech) so participant queries cannot access application tables:

1. Create a Neon project (e.g., `sql-arena`).
2. Inside the Neon SQL Editor (or Console), create:
   - **Application database:** `sql_arena_db` with dedicated owner role `sql_arena_app`.
   - **Sandbox execution database:** `sql_arena_sandbox` with runner role `sql_arena_runner` and unprivileged `NOLOGIN` read-only role `sql_arena_readonly`.
3. Run the isolation SQL printed by:
   ```bash
   python manage.py setup_sql_sandbox
   ```
   (On managed Neon instances, create the roles/databases in the Neon console or SQL editor with `REVOKE ALL` on `sql_arena_db` from `sql_arena_runner` and `sql_arena_readonly`.)
4. Copy both SSL-enabled PostgreSQL connection strings (ending with `?sslmode=require`):
   - `DATABASE_URL` -> points to `sql_arena_db` as `sql_arena_app`
   - `SQL_RUNNER_DATABASE_URL` -> points to `sql_arena_sandbox` as `sql_arena_runner`

---

## 4. Step 3 — Deploy Django on Render

### Option A: Using `render.yaml` (Blueprint)
1. In the [Render Dashboard](https://dashboard.render.com), click **New + -> Blueprint**.
2. Connect your GitHub repository.
3. Render detects `render.yaml` automatically. Enter your `DATABASE_URL` and `SQL_RUNNER_DATABASE_URL` values when prompted.

### Option B: Manual Web Service Setup
1. Click **New + -> Web Service** and connect your GitHub repository.
2. Configure:
   - **Runtime:** Python 3
   - **Build Command:** `./build.sh` (or `chmod +x build.sh && ./build.sh` if executable bit is unset on Windows)
   - **Start Command:** `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
   - **Health Check Path:** `/healthz/`
   - **Instance Type:** Free

> **Windows Git Tip:** If committing `build.sh` from Windows, mark it executable in Git so Render can run `./build.sh` directly:
> ```bash
> git update-index --chmod=+x build.sh
> ```

### Required Environment Variables on Render

| Variable | Value / Example |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.prod` |
| `DJANGO_SECRET_KEY` | Long random secret string (50+ characters) |
| `DJANGO_ALLOWED_HOSTS` | `your-service.onrender.com` (also auto-populated from `RENDER_EXTERNAL_HOSTNAME`) |
| `CSRF_TRUSTED_ORIGINS` | `https://your-service.onrender.com` (also auto-populated from `RENDER_EXTERNAL_HOSTNAME`) |
| `DATABASE_URL` | Neon `sql_arena_db` URL (`postgresql://...?sslmode=require`) |
| `SQL_RUNNER_DATABASE_URL` | Neon `sql_arena_sandbox` URL (`postgresql://...?sslmode=require`) |
| `SQL_RUNNER_READONLY_ROLE` | `sql_arena_readonly` (leave blank if your DB plan prohibits `CREATE ROLE`) |
| `SQL_RUNNER_STATEMENT_TIMEOUT_MS` | `3000` |
| `SQL_RUNNER_LOCK_TIMEOUT_MS` | `1000` |
| `SQL_RUNNER_MAX_ROWS` | `200` |
| `TIME_ZONE` | `UTC` (or your preferred IANA timezone) |
| `ADMIN_USERNAME` *(initial deploy only)* | Your initial admin username |
| `ADMIN_EMAIL` *(initial deploy only)* | Your admin email |
| `ADMIN_PASSWORD` *(initial deploy only)* | Strong initial password — **delete this env var after first login** |

---

## 5. Database Migrations & Static File Configuration

- **Static Files:** Handled by **WhiteNoise** (`whitenoise.storage.CompressedManifestStaticFilesStorage` in `config/settings/base.py`). During deployment, `build.sh` runs `python manage.py collectstatic --no-input` into `staticfiles/`, which Gunicorn + WhiteNoise serve directly over HTTPS with cache-busting hashes.
- **Database Migrations:** `build.sh` runs `python manage.py migrate --no-input` on every deploy. To run migrations manually from a local machine against Neon:
  ```bash
  # Temporarily export production DATABASE_URL in your shell
  python manage.py migrate
  ```
- **Initial Admin Creation:** Render's free tier does not offer an interactive shell. `build.sh` runs `python manage.py ensure_admin`, which idempotently creates the initial admin user from `ADMIN_USERNAME` / `ADMIN_EMAIL` / `ADMIN_PASSWORD` on first deploy. Once created, remove `ADMIN_PASSWORD` from Render environment variables.

---

## 6. Free-Tier Limitations & Mitigations

### Render Free Web Service Limitations
1. **Spin-down after 15 minutes of inactivity:** Cold starts take ~30–50 seconds.
   - *Mitigation:* Open the examination link 1–2 minutes before sharing it with participants so the instance is warm.
2. **512 MB RAM & shared CPU:**
   - *Mitigation:* `Procfile` restricts Gunicorn to `--workers 2 --threads 4`, and `SQL_RUNNER_STATEMENT_TIMEOUT_MS=3000` + `SQL_RUNNER_MAX_ROWS=200` cap runaway SQL memory/CPU usage.
3. **Ephemeral filesystem:** Local files written during runtime vanish on redeploy/restart.
   - *Mitigation:* Zero persistent state is stored on disk; all application data is in Neon PostgreSQL and static files are compiled during build.
4. **750 free instance hours/month & no interactive SSH shell:**
   - *Mitigation:* Migrations and initial admin creation are automated in `build.sh`.

### Neon Free Tier Limitations
1. **Auto-suspend after ~5 minutes of inactivity:** First query after suspension incurs ~0.5–2s wake-up delay.
   - *Mitigation:* `dj_database_url.parse(..., conn_max_age=600, conn_health_checks=True)` automatically verifies and refreshes dropped connections.
2. **Storage (0.5 GB) & compute hour caps:**
   - *Mitigation:* Participant queries run inside rolled-back transactions (`conn.rollback()`), leaving zero persistent tables or data bloat in `sql_arena_sandbox`.

---

## 7. Backup & Recovery Strategy

Even on free tiers, protect your examinations, participant submissions, and results with layered backups:

1. **Scheduled `pg_dump` Backups (Recommended):**
   - Use a scheduled GitHub Actions workflow (or local cron script) to dump `sql_arena_db` daily using `pg_dump`:
     ```bash
     pg_dump "$DATABASE_URL" --format=custom --no-owner --no-acl -f sql_arena_backup_$(date +%F).dump
     ```
   - Store dumps in a private storage bucket or encrypted GitHub Actions artifact (never commit database dumps to a public repo).
2. **Portable Django JSON Fixtures (Exam Content Backup):**
   - Export examinations, questions, and datasets cleanly:
     ```bash
     python manage.py dumpdata exams --indent 2 > exams_backup.json
     ```
3. **Neon Branching / Point-in-Time Restore:**
   - Use Neon's branching feature to snapshot `sql_arena_db` right before major schema migrations or high-stakes exams (subject to Neon free-tier history retention).
4. **Exporting Results After Every Exam:**
   - Download the **CSV** or **Excel (`.xlsx`)** report from `/admin/exams/<id>/results/` immediately after each exam concludes.
5. **Restore Procedure:**
   ```bash
   pg_restore --clean --if-exists --no-owner --no-acl -d "$DATABASE_URL" sql_arena_backup_YYYY-MM-DD.dump
   ```
   Test restores periodically into a temporary Neon branch to verify backup integrity.
