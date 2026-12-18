"""Public service facade for SQL execution and automated evaluation."""
from decimal import Decimal

from .evaluator import EvaluationResult, MarkingStrategy, evaluate_query_result
from .executor import SqlExecutionResult, execute_isolated_sql
from .validators import ValidationResult, validate_read_only_sql


def execute_admin_preview_query(*, datasets, sql: str) -> SqlExecutionResult:
    """Execute an admin test query in the isolated PostgreSQL sandbox."""
    return execute_isolated_sql(datasets=datasets, sql=sql, validate_read_only=True)


def execute_participant_query(*, question, sql: str) -> SqlExecutionResult:
    """Execute a participant's SQL query safely against a question's datasets."""
    datasets = list(question.datasets.order_by("display_order", "id"))
    if not datasets:
        return SqlExecutionResult(
            success=False,
            error="This question has no dataset configured.",
        )
    return execute_isolated_sql(datasets=datasets, sql=sql, validate_read_only=True)


def evaluate_participant_submission(
    *,
    question,
    sql: str,
    strategy: MarkingStrategy | None = None,
) -> tuple[SqlExecutionResult, EvaluationResult | None]:
    """
    Execute a participant's SQL query and automatically evaluate it against
    the question's private expected_output.
    """
    exec_result = execute_participant_query(question=question, sql=sql)
    if not exec_result.success:
        return exec_result, None

    evaluation = evaluate_query_result(
        actual_columns=exec_result.columns,
        actual_rows=exec_result.rows,
        expected_output=question.expected_output,
        max_marks=Decimal(question.marks),
        order_matters=question.order_matters,
        strategy=strategy,
    )
    return exec_result, evaluation


__all__ = [
    "EvaluationResult",
    "MarkingStrategy",
    "SqlExecutionResult",
    "ValidationResult",
    "evaluate_participant_submission",
    "evaluate_query_result",
    "execute_admin_preview_query",
    "execute_participant_query",
    "validate_read_only_sql",
]
