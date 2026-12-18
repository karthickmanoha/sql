# SQL Arena — Online SQL Examination & Practice Platform

SQL Arena is a full-stack Django and PostgreSQL assessment platform (inspired by HackerRank/LeetCode) for creating timed SQL examinations, executing participant queries in an isolated read-only PostgreSQL sandbox, automatically grading results, and publishing live leaderboards.

---

## Key Features

- **Admin Portal** (`/admin/login/`, `/admin/dashboard/`):
  - Dashboard KPIs: total/published examinations, total participants, completed attempts, and average marks.
  - Examination CRUD, publish/unpublish/close lifecycle controls, optional time windows, and shareable UUID exam links.
  - Multi-table SQL Question Management (`CREATE TABLE` + `INSERT INTO` datasets), drag-and-drop & arrow reordering, CodeMirror PostgreSQL syntax highlighting, and interactive Admin Preview & Expected Output testing.
  - Detailed Participant Results, SQL query inspection per question, live leaderboards, and formula-safe **CSV** and **Excel (`.xlsx`)** exports.
- **Participant Experience** (`/exam/<share_token>/`):
  - Name-only entry (no registration required) with duplicate-attempt prevention and session-bound attempt resumption.
  - Distraction-free split-pane workspace with schema viewer, CodeMirror PostgreSQL editor (`Ctrl+Enter` to run), AJAX query execution, multiple executions before submission, and a server-enforced countdown timer with automatic submission on expiry.
- **Isolated SQL Execution & Automated Evaluation** (`apps/sql_runner/`):
  - Read-only statement validation (`SELECT` and read-only `WITH` CTEs only; blocks DML/DDL/DCL, writable CTEs, stacked queries, `pg_sleep`, file functions, and system catalogs).
  - Separate `SQL_RUNNER_DATABASE_URL` sandbox database, ephemeral per-query schemas, optional `SET LOCAL ROLE` read-only role, `SET LOCAL TRANSACTION READ ONLY`, statement/lock timeouts, row caps, and automatic transaction rollback.
  - Automatic comparison supporting column validation, order-sensitive/insensitive row matching, duplicate-row preservation, `NULL` distinction, `Decimal`/`int`/`float` equivalence, and extensible `MarkingStrategy` scoring.

---

## Tech Stack

- **Backend:** Python 3.11+, Django 5.2, Django ORM, Gunicorn, WhiteNoise
- **Frontend:** HTML5, CSS3, Bootstrap 5, Bootstrap Icons, Vanilla JS (Fetch API), CodeMirror 5 (PostgreSQL mode)
- **Databases:** PostgreSQL (application storage + separate isolated sandbox database)
- **Exports:** `openpyxl` (`.xlsx`) & Python `csv`

---

## Local Development Setup

### 1. Create Virtual Environment & Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your credentials:

```powershell
copy .env.example .env
```

> **Note:** If `DATABASE_URL` is omitted in development (`config.settings.dev`), Django falls back to a local `db.sqlite3` file for quick UI checks only. Always configure PostgreSQL (`DATABASE_URL` and `SQL_RUNNER_DATABASE_URL`) for realistic usage and query execution.

### 3. Provision Local PostgreSQL Databases

Print the isolated sandbox setup SQL and apply it using `psql` or pgAdmin:

```powershell
python manage.py setup_sql_sandbox
```

Create your application database (`sql_arena_db`) and sandbox database (`sql_arena_sandbox`) with separate roles so participant queries never run with application database credentials.

### 4. Run Migrations & Create an Admin Account

```powershell
python manage.py migrate
python manage.py createsuperuser
```

### 5. Run the Server & Tests

```powershell
python manage.py runserver
python manage.py test
```

Open `http://127.0.0.1:8000/admin/login/` to sign in to the Admin Portal.

---

## Deployment

See [DEPLOYMENT.md](DEPLOYMENT.md) for complete instructions to deploy SQL Arena on **GitHub + Render + Neon** (free tier), including static file configuration, database migrations, free-tier limitations, and backup strategies.
