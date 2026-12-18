"""Management command displaying PostgreSQL sandbox database and role setup SQL."""
from django.core.management.base import BaseCommand


SANDBOX_BOOTSTRAP_SQL = """
-- 1. Create a dedicated sandbox database completely separate from the application DB:
CREATE DATABASE sql_arena_sandbox;

-- 2. Create the runner connection role (used ONLY to seed ephemeral schemas per query)
--    and an unprivileged NOLOGIN read-only role assumed via SET LOCAL ROLE:
CREATE ROLE sql_arena_runner WITH LOGIN PASSWORD 'change_me_strong_password';
CREATE ROLE sql_arena_readonly NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;

-- 3. Restrict privileges on the application database (replace sql_arena_db if different):
REVOKE ALL ON DATABASE sql_arena_db FROM PUBLIC;
REVOKE ALL ON DATABASE sql_arena_db FROM sql_arena_runner;
REVOKE ALL ON DATABASE sql_arena_db FROM sql_arena_readonly;

-- 4. Grant sandbox-only access on sql_arena_sandbox:
\\c sql_arena_sandbox
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT, CREATE ON DATABASE sql_arena_sandbox TO sql_arena_runner;
GRANT sql_arena_readonly TO sql_arena_runner;
""".strip()


class Command(BaseCommand):
    help = "Print the PostgreSQL SQL statements to provision an isolated read-only SQL sandbox."

    def handle(self, *args, **options) -> None:
        self.stdout.write(self.style.SUCCESS("=== SQL Arena Isolated Sandbox Setup SQL ==="))
        self.stdout.write(SANDBOX_BOOTSTRAP_SQL)
        self.stdout.write(
            "\nConfigure in .env:\n"
            "  SQL_RUNNER_DATABASE_URL=postgresql://sql_arena_runner:change_me_strong_password@localhost:5432/sql_arena_sandbox\n"
            "  SQL_RUNNER_READONLY_ROLE=sql_arena_readonly\n"
        )
