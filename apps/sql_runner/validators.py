"""SQL statement validation to permit only safe read-only SELECT and CTE queries."""
from dataclasses import dataclass
import re

import sqlparse
from sqlparse.sql import Identifier, TokenList
from sqlparse.tokens import Comment, Keyword, Name, Punctuation, String, Whitespace

MAX_SQL_LENGTH = 20_000

# Statements / keywords that must never appear outside string literals/comments
FORBIDDEN_KEYWORDS = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "TRUNCATE",
        "REPLACE",
        "MERGE",
        "UPSERT",
        "GRANT",
        "REVOKE",
        "COMMIT",
        "ROLLBACK",
        "SAVEPOINT",
        "RELEASE",
        "BEGIN",
        "START",
        "TRANSACTION",
        "SET",
        "RESET",
        "SHOW",
        "COPY",
        "CALL",
        "DO",
        "EXECUTE",
        "PREPARE",
        "DEALLOCATE",
        "LOCK",
        "VACUUM",
        "ANALYZE",
        "CLUSTER",
        "REINDEX",
        "EXPLAIN",
        "LISTEN",
        "NOTIFY",
        "UNLISTEN",
        "LOAD",
        "IMPORT",
        "SECURITY",
        "DISCARD",
        "CHECKPOINT",
        "INTO",  # blocks SELECT ... INTO new_table
        "RETURNING",
    }
)

# PostgreSQL administrative, file-I/O, sleep, and system functions
FORBIDDEN_FUNCTIONS = frozenset(
    {
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "pg_stat_file",
        "pg_stat_activity",
        "lo_import",
        "lo_export",
        "lo_get",
        "lo_put",
        "lo_create",
        "lo_unlink",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_send_query",
        "query_to_xml",
        "query_to_json",
        "cursor_to_xml",
        "current_setting",
        "set_config",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "inet_server_addr",
        "inet_client_addr",
        "pg_backend_pid",
        "pg_postmaster_start_time",
        "txid_current",
        "pg_current_xact_id",
    }
)

FORBIDDEN_SCHEMA_PATTERN = re.compile(
    r"\b(pg_catalog|information_schema|pg_toast|pg_temp|public)\s*\.",
    re.IGNORECASE,
)

LOCKING_CLAUSE_PATTERN = re.compile(
    r"\bFOR\s+(?:UPDATE|NO\s+KEY\s+UPDATE|SHARE|KEY\s+SHARE)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating an SQL query string."""

    is_valid: bool
    cleaned_sql: str = ""
    error: str = ""


def _iter_meaningful_tokens(token_list: TokenList):
    """Yield leaf tokens excluding whitespace, comments, and string literals."""
    for token in token_list.tokens:
        if token.ttype in Whitespace or token.ttype in Comment:
            continue
        if token.ttype in String or (token.ttype and token.ttype in String):
            continue
        if token.is_group:
            yield from _iter_meaningful_tokens(token)
        else:
            yield token


def _strip_comments(sql: str) -> str:
    """Return SQL with comments removed while preserving string literals."""
    return sqlparse.format(sql, strip_comments=True).strip()


def validate_read_only_sql(raw_sql: str) -> ValidationResult:
    """
    Validate that raw_sql is a single, read-only SELECT or WITH (CTE) query.

    Rejects multi-statement payloads, DML/DDL/DCL commands, writable CTEs,
    locking clauses, SELECT INTO, system schema references, and dangerous
    PostgreSQL functions.
    """
    if not raw_sql or not raw_sql.strip():
        return ValidationResult(is_valid=False, error="Please enter an SQL query.")

    if len(raw_sql) > MAX_SQL_LENGTH:
        return ValidationResult(
            is_valid=False,
            error=f"Query exceeds maximum allowed length of {MAX_SQL_LENGTH} characters.",
        )

    statements = [stmt.strip() for stmt in sqlparse.split(raw_sql) if stmt.strip()]
    # Ignore empty/comment-only trailing fragments after splitting
    non_comment_statements = [
        stmt for stmt in statements if _strip_comments(stmt).rstrip(";").strip()
    ]

    if not non_comment_statements:
        return ValidationResult(is_valid=False, error="Please enter an SQL query.")

    if len(non_comment_statements) > 1:
        return ValidationResult(
            is_valid=False,
            error="Multiple SQL statements are not allowed. Execute one query at a time.",
        )

    cleaned_sql = non_comment_statements[0].rstrip(";").strip()
    comment_free = _strip_comments(cleaned_sql)

    if LOCKING_CLAUSE_PATTERN.search(comment_free):
        return ValidationResult(
            is_valid=False,
            error="Row-locking clauses (FOR UPDATE / FOR SHARE) are not allowed.",
        )

    parsed_list = sqlparse.parse(comment_free)
    if not parsed_list:
        return ValidationResult(is_valid=False, error="Unable to parse SQL query.")

    statement = parsed_list[0]
    meaningful = list(_iter_meaningful_tokens(statement))
    if not meaningful:
        return ValidationResult(is_valid=False, error="Please enter an SQL query.")

    # Leading keyword must strictly be SELECT or WITH
    first_token = meaningful[0]
    first_upper = first_token.value.upper()
    if first_upper not in {"SELECT", "WITH"}:
        return ValidationResult(
            is_valid=False,
            error="Only read-only SELECT queries and read-only CTEs (WITH ... SELECT) are allowed.",
        )

    # Walk all non-string, non-comment tokens to block dangerous keywords/functions
    seen_select = first_upper == "SELECT"
    lowered_no_strings = re.sub(r"'([^']|'')*'", "''", comment_free)
    schema_match = FORBIDDEN_SCHEMA_PATTERN.search(lowered_no_strings)
    if schema_match:
        schema_name = schema_match.group(1).lower()
        return ValidationResult(
            is_valid=False,
            error=f"Access to system or restricted schema '{schema_name}' is not permitted.",
        )

    for idx, token in enumerate(meaningful):
        upper_val = token.value.upper()
        lower_val = token.value.casefold()

        if token.is_keyword and upper_val == "SELECT":
            seen_select = True

        # Check keyword tokens AND bare word tokens that may be keywords in nested CTEs
        if (token.is_keyword or token.ttype in Name) and upper_val in FORBIDDEN_KEYWORDS:
            return ValidationResult(
                is_valid=False,
                error=f"Disallowed SQL operation '{upper_val}'. Only read-only queries are permitted.",
            )

        # Check function calls like pg_sleep(5)
        if lower_val in FORBIDDEN_FUNCTIONS:
            next_tok = meaningful[idx + 1] if idx + 1 < len(meaningful) else None
            if next_tok is not None and (
                next_tok.ttype in Punctuation and next_tok.value == "("
            ):
                return ValidationResult(
                    is_valid=False,
                    error=f"Function '{lower_val}()' is not permitted in the SQL sandbox.",
                )

    if not seen_select:
        return ValidationResult(
            is_valid=False,
            error="Query must contain a SELECT statement.",
        )

    return ValidationResult(is_valid=True, cleaned_sql=cleaned_sql)
