"""Automated SQL output comparison and extensible marking engine."""
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
import json
from typing import Any
import uuid


@dataclass(frozen=True)
class ComparisonResult:
    """Detailed outcome of comparing actual query output against expected output."""

    is_match: bool
    reason: str = ""
    matched_rows: int = 0
    expected_row_count: int = 0
    actual_row_count: int = 0


@dataclass(frozen=True)
class EvaluationResult:
    """Final grading result for a participant's SQL submission."""

    is_correct: bool
    marks_awarded: Decimal
    max_marks: Decimal
    comparison: ComparisonResult


class MarkingStrategy(ABC):
    """Base strategy for awarding marks (enables future partial marking)."""

    @abstractmethod
    def score(self, *, max_marks: Decimal, comparison: ComparisonResult) -> Decimal:
        """Return marks awarded for a comparison result."""


class AllOrNothingMarkingStrategy(MarkingStrategy):
    """Default all-or-nothing grading: full marks on exact output match, else 0."""

    def score(self, *, max_marks: Decimal, comparison: ComparisonResult) -> Decimal:
        if comparison.is_match:
            return Decimal(max_marks).quantize(Decimal("0.01"))
        return Decimal("0.00")


def normalize_cell(value: Any) -> tuple[str, Any]:
    """
    Convert a result cell into a canonical, hashable (type_tag, value) pair.

    - Preserves NULL distinctly from empty strings, 0, or False.
    - Distinguishes booleans from integers.
    - Normalizes int, float, and Decimal values so 10 == 10.0 == Decimal('10.00').
    """
    if value is None:
        return ("null", None)

    # Check bool before int because bool subclasses int in Python
    if isinstance(value, bool):
        return ("bool", value)

    if isinstance(value, (int, float, Decimal)):
        try:
            dec = Decimal(str(value))
            # Convert -0 to 0 and normalize trailing fractional zeros
            dec = dec + Decimal(0)
            # Round tiny float representation noise if needed, then strip trailing zeros
            normalized = dec.normalize()
            return ("num", normalized)
        except InvalidOperation:
            return ("str", str(value))

    if isinstance(value, (datetime, date, time)):
        return ("dt", value.isoformat())

    if isinstance(value, uuid.UUID):
        return ("str", str(value))

    if isinstance(value, (list, dict)):
        return ("json", json.dumps(value, sort_keys=True))

    return ("str", str(value))


def normalize_row(row: list[Any] | tuple[Any, ...]) -> tuple[tuple[str, Any], ...]:
    """Normalize an entire row into a hashable tuple of canonical cells."""
    return tuple(normalize_cell(cell) for cell in row)


def compare_query_outputs(
    *,
    actual_columns: list[str],
    actual_rows: list[list[Any]],
    expected_output: dict,
    order_matters: bool = False,
) -> ComparisonResult:
    """
    Compare actual SQL query output against admin-defined expected output.

    Rules:
    - Column count and column names must match (case-insensitive SQL identifier folding).
    - Duplicate rows are preserved.
    - NULL values and numeric decimals are handled accurately.
    - Row ordering is enforced only when order_matters=True.
    """
    if not expected_output or "columns" not in expected_output or "rows" not in expected_output:
        return ComparisonResult(
            is_match=False,
            reason="Question expected output is not configured.",
            actual_row_count=len(actual_rows),
        )

    expected_columns = expected_output.get("columns", [])
    expected_rows = expected_output.get("rows", [])

    norm_actual_cols = [str(c).strip().casefold() for c in actual_columns]
    norm_expected_cols = [str(c).strip().casefold() for c in expected_columns]

    if norm_actual_cols != norm_expected_cols:
        return ComparisonResult(
            is_match=False,
            reason="Column names or column order did not match expected output.",
            expected_row_count=len(expected_rows),
            actual_row_count=len(actual_rows),
        )

    norm_actual_rows = [normalize_row(row) for row in actual_rows]
    norm_expected_rows = [normalize_row(row) for row in expected_rows]

    if len(norm_actual_rows) != len(norm_expected_rows):
        return ComparisonResult(
            is_match=False,
            reason="Returned row count did not match expected output.",
            expected_row_count=len(norm_expected_rows),
            actual_row_count=len(norm_actual_rows),
        )

    if order_matters:
        is_match = norm_actual_rows == norm_expected_rows
        matched_rows = sum(
            1 for a, e in zip(norm_actual_rows, norm_expected_rows) if a == e
        )
        reason = "" if is_match else "Row values or row ordering did not match expected output."
    else:
        actual_counts = Counter(norm_actual_rows)
        expected_counts = Counter(norm_expected_rows)
        is_match = actual_counts == expected_counts
        matched_rows = sum((actual_counts & expected_counts).values())
        reason = "" if is_match else "Returned rows did not match expected output."

    return ComparisonResult(
        is_match=is_match,
        reason=reason,
        matched_rows=matched_rows,
        expected_row_count=len(norm_expected_rows),
        actual_row_count=len(norm_actual_rows),
    )


def evaluate_query_result(
    *,
    actual_columns: list[str],
    actual_rows: list[list[Any]],
    expected_output: dict,
    max_marks: Decimal,
    order_matters: bool = False,
    strategy: MarkingStrategy | None = None,
) -> EvaluationResult:
    """Compare output and compute marks using the configured MarkingStrategy."""
    scorer = strategy or AllOrNothingMarkingStrategy()
    comparison = compare_query_outputs(
        actual_columns=actual_columns,
        actual_rows=actual_rows,
        expected_output=expected_output,
        order_matters=order_matters,
    )
    marks_awarded = scorer.score(max_marks=max_marks, comparison=comparison)
    return EvaluationResult(
        is_correct=comparison.is_match,
        marks_awarded=marks_awarded,
        max_marks=Decimal(max_marks).quantize(Decimal("0.01")),
        comparison=comparison,
    )
