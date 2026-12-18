"""Isolated PostgreSQL query executor with defense-in-depth protections."""
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
import os
import re
import time as py_time
from typing import Any
import uuid

from django.conf import settings
import psycopg
from psycopg import sql as psql
import sqlparse

from .validators import validate_read_only_sql

SAFE_ROLE_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")


@dataclass
class SqlExecutionResult:
    """Structured outcome of executing an SQL query in the isolated sandbox."""

    success: bool
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    execution_time_ms: int = 0
    error: str = ""
    sandbox_configured: bool = True


def _serialize_cell(value: Any) -> Any:
    """Convert PostgreSQL Python values into JSON-safe primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        digits_count = len(str(value).replace("-", "").replace(".", ""))
        return float(value) if digits_count <= 15 else str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, dict)):
        return value
    return str(value)


def _split_nonempty_statements(sql_text: str) -> list[str]:
    """Split an SQL script into trimmed non-empty statements."""
    return [stmt.strip() for stmt in sqlparse.split(sql_text or "") if stmt.strip()]


def _format_pg_error(exc: psycopg.Error) -> str:
    """Extract a clean, participant-safe PostgreSQL error message."""
    raw = str(exc).strip()
    if not raw:
        return "SQL execution error."
    first_line = raw.splitlines()[0]
    if "statement timeout" in raw.lower() or "canceling statement due to statement timeout" in raw.lower():
        return "Query execution timed out. Please optimize your SQL query."
    if "read-only transaction" in raw.lower():
        return "Write operations are blocked in the read-only execution sandbox."
    return first_line


def execute_isolated_sql(
    *,
    datasets,
    sql: str,
    validate_read_only: bool = True,
) -> SqlExecutionResult:
    """
    Execute an SQL query against a question's datasets inside a completely
    isolated PostgreSQL database and rolled-back read-only transaction.
    """
    runner_cfg = getattr(settings, "SQL_RUNNER_CONFIG", {})
    sandbox_url = (runner_cfg.get("DATABASE_URL") or "").strip()
    readonly_role = (runner_cfg.get("READONLY_ROLE") or "").strip()
    timeout_ms = int(runner_cfg.get("STATEMENT_TIMEOUT_MS", 3000))
    lock_timeout_ms = int(runner_cfg.get("LOCK_TIMEOUT_MS", 1000))
    max_rows = int(runner_cfg.get("MAX_ROWS", 200))

    if not sandbox_url:
        return SqlExecutionResult(
            success=False,
            sandbox_configured=False,
            error=(
                "Isolated SQL sandbox is not configured. Set SQL_RUNNER_DATABASE_URL "
                "to a dedicated PostgreSQL sandbox database."
            ),
        )

    app_db_url = (os.environ.get("DATABASE_URL") or "").strip()
    if app_db_url and sandbox_url == app_db_url:
        return SqlExecutionResult(
            success=False,
            sandbox_configured=False,
            error=(
                "Security configuration error: SQL_RUNNER_DATABASE_URL must never "
                "match the application DATABASE_URL."
            ),
        )

    if readonly_role and not SAFE_ROLE_PATTERN.match(readonly_role):
        return SqlExecutionResult(
            success=False,
            sandbox_configured=False,
            error="Invalid SQL_RUNNER_READONLY_ROLE identifier.",
        )

    if validate_read_only:
        validation = validate_read_only_sql(sql)
        if not validation.is_valid:
            return SqlExecutionResult(success=False, error=validation.error)
        query_sql = validation.cleaned_sql
    else:
        statements = _split_nonempty_statements(sql)
        if len(statements) != 1:
            return SqlExecutionResult(
                success=False,
                error="Please execute a single SQL statement.",
            )
        query_sql = statements[0].rstrip(";").strip()

    schema_name = f"sandbox_{uuid.uuid4().hex[:16]}"
    start = py_time.perf_counter()

    try:
        with psycopg.connect(sandbox_url, autocommit=False, connect_timeout=5) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        psql.SQL("SET LOCAL lock_timeout = {}").format(
                            psql.Literal(f"{lock_timeout_ms}ms")
                        )
                    )
                    cur.execute(
                        psql.SQL("SET LOCAL statement_timeout = {}").format(
                            psql.Literal(f"{timeout_ms}ms")
                        )
                    )
                    cur.execute(
                        psql.SQL("CREATE SCHEMA {}").format(psql.Identifier(schema_name))
                    )
                    cur.execute(
                        psql.SQL("SET LOCAL search_path TO {}").format(
                            psql.Identifier(schema_name)
                        )
                    )

                    for dataset in datasets:
                        for ddl in _split_nonempty_statements(dataset.schema_sql):
                            cur.execute(ddl)
                        for dml in _split_nonempty_statements(dataset.seed_sql):
                            cur.execute(dml)

                    if readonly_role:
                        cur.execute(
                            psql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                                psql.Identifier(schema_name),
                                psql.Identifier(readonly_role),
                            )
                        )
                        cur.execute(
                            psql.SQL(
                                "GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}"
                            ).format(
                                psql.Identifier(schema_name),
                                psql.Identifier(readonly_role),
                            )
                        )
                        cur.execute(
                            psql.SQL("SET LOCAL ROLE {}").format(
                                psql.Identifier(readonly_role)
                            )
                        )

                    # Enforce transaction-level read-only mode before user query
                    cur.execute("SET LOCAL TRANSACTION READ ONLY")
                    cur.execute(query_sql)

                    if cur.description is None:
                        return SqlExecutionResult(
                            success=False,
                            error="The query did not return a result set.",
                        )

                    columns = [desc.name for desc in cur.description]
                    fetched = cur.fetchmany(max_rows + 1)
                    truncated = len(fetched) > max_rows
                    rows = [
                        [_serialize_cell(cell) for cell in row]
                        for row in fetched[:max_rows]
                    ]
                    elapsed_ms = int((py_time.perf_counter() - start) * 1000)

                    return SqlExecutionResult(
                        success=True,
                        columns=columns,
                        rows=rows,
                        row_count=len(rows),
                        truncated=truncated,
                        execution_time_ms=elapsed_ms,
                    )
            finally:
                conn.rollback()
    except psycopg.Error as exc:
        elapsed_ms = int((py_time.perf_counter() - start) * 1000)
        return SqlExecutionResult(
            success=False,
            execution_time_ms=elapsed_ms,
            error=_format_pg_error(exc),
        )
