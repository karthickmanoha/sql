"""Utility functions for SQL parsing and expected output normalization."""
import json
import re
from typing import Any

import sqlparse

CREATE_TABLE_PATTERN = re.compile(
    r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r'(?:(?:"?[a-zA-Z_][a-zA-Z0-9_$]*"?)\.)?'
    r'("?[a-zA-Z_][a-zA-Z0-9_$]*"?)',
    re.IGNORECASE,
)


def extract_table_names(schema_sql: str) -> list[str]:
    """Extract unique table names from CREATE TABLE statements in schema_sql."""
    if not schema_sql or not schema_sql.strip():
        return []

    found: list[str] = []
    seen: set[str] = set()

    for statement in sqlparse.split(schema_sql):
        cleaned = statement.strip()
        if not cleaned:
            continue
        for match in CREATE_TABLE_PATTERN.finditer(cleaned):
            raw_name = match.group(1).strip('"')
            normalized = raw_name.casefold()
            if normalized not in seen:
                seen.add(normalized)
                found.append(raw_name)
    return found


def validate_expected_output_payload(payload: Any) -> dict:
    """
    Validate and normalize expected output JSON structure.

    Expected schema:
        {"columns": ["col1", "col2"], "rows": [[val1, val2], ...]}
    """
    if isinstance(payload, str):
        stripped = payload.strip()
        if not stripped:
            return {}
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in expected output: {exc.msg}") from exc

    if not payload:
        return {}

    if not isinstance(payload, dict):
        raise ValueError(
            'Expected output must be a JSON object like {"columns": [...], "rows": [...]}.'
        )

    columns = payload.get("columns")
    rows = payload.get("rows")

    if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
        raise ValueError('"columns" must be a JSON list of column name strings.')

    if not isinstance(rows, list):
        raise ValueError('"rows" must be a JSON list of row arrays.')

    expected_width = len(columns)
    for idx, row in enumerate(rows, start=1):
        if not isinstance(row, list):
            raise ValueError(f"Row {idx} must be a JSON array.")
        if expected_width > 0 and len(row) != expected_width:
            raise ValueError(
                f"Row {idx} has {len(row)} values, expected {expected_width} to match columns."
            )

    return {"columns": columns, "rows": rows}


def format_json_pretty(data: Any) -> str:
    """Format JSON object cleanly for textarea editing."""
    if not data:
        return ""
    return json.dumps(data, indent=2)
