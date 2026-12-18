from decimal import Decimal
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from .evaluator import (
    ComparisonResult,
    MarkingStrategy,
    compare_query_outputs,
    evaluate_query_result,
)
from .executor import execute_isolated_sql
from .validators import validate_read_only_sql


class HalfPartialStrategy(MarkingStrategy):
    """Test custom strategy proving partial marking extensibility."""

    def score(self, *, max_marks: Decimal, comparison: ComparisonResult) -> Decimal:
        if comparison.is_match:
            return Decimal(max_marks).quantize(Decimal("0.01"))
        if comparison.expected_row_count > 0 and comparison.matched_rows > 0:
            ratio = Decimal(comparison.matched_rows) / Decimal(comparison.expected_row_count)
            return (Decimal(max_marks) * ratio).quantize(Decimal("0.01"))
        return Decimal("0.00")


class SqlValidatorTests(SimpleTestCase):
    def test_allows_safe_select_and_cte_queries(self) -> None:
        valid_queries = [
            "SELECT id, name FROM employees ORDER BY id;",
            "/* comment */ SELECT status, COUNT(*) AS cnt FROM orders WHERE action = 'DELETE' GROUP BY status HAVING COUNT(*) > 1;",
            "WITH high_earners AS (SELECT id, salary FROM employees WHERE salary > 100000) SELECT * FROM high_earners;",
            "SELECT e.name, d.name FROM employees e JOIN departments d ON e.dept_id = d.id;",
        ]
        for sql in valid_queries:
            res = validate_read_only_sql(sql)
            self.assertTrue(res.is_valid, f"Expected valid for: {sql}, got error: {res.error}")

    def test_blocks_destructive_stacked_and_system_queries(self) -> None:
        blocked_queries = [
            "",
            "DROP TABLE employees;",
            "DELETE FROM employees WHERE id = 1;",
            "INSERT INTO employees VALUES (1, 'x');",
            "UPDATE employees SET salary = 0;",
            "CREATE TABLE hack (x INT);",
            "SELECT 1; DROP TABLE employees;",
            "WITH d AS (DELETE FROM employees RETURNING *) SELECT * FROM d;",
            "SELECT * INTO temp_copy FROM employees;",
            "SELECT * FROM employees FOR UPDATE;",
            "SELECT pg_sleep(5);",
            "SELECT * FROM pg_catalog.pg_tables;",
            "SELECT * FROM information_schema . tables;",
            "SELECT current_setting('is_superuser');",
        ]
        for sql in blocked_queries:
            res = validate_read_only_sql(sql)
            self.assertFalse(res.is_valid, f"Expected blocked for: {sql}")


class SqlExecutorIsolationTests(SimpleTestCase):
    @override_settings(SQL_RUNNER_CONFIG={"DATABASE_URL": "", "STATEMENT_TIMEOUT_MS": 3000, "MAX_ROWS": 200})
    def test_unconfigured_sandbox_refuses_execution(self) -> None:
        ds = SimpleNamespace(schema_sql="CREATE TABLE t (id INT);", seed_sql="")
        result = execute_isolated_sql(datasets=[ds], sql="SELECT 1;")
        self.assertFalse(result.success)
        self.assertFalse(result.sandbox_configured)

    @override_settings(
        SQL_RUNNER_CONFIG={
            "DATABASE_URL": "postgresql://app:secret@localhost:5432/app_db",
            "STATEMENT_TIMEOUT_MS": 3000,
            "MAX_ROWS": 200,
        }
    )
    @patch.dict(os.environ, {"DATABASE_URL": "postgresql://app:secret@localhost:5432/app_db"})
    def test_rejects_same_credentials_as_app_database(self) -> None:
        ds = SimpleNamespace(schema_sql="CREATE TABLE t (id INT);", seed_sql="")
        result = execute_isolated_sql(datasets=[ds], sql="SELECT 1;")
        self.assertFalse(result.success)
        self.assertIn("must never match", result.error)

    @override_settings(
        SQL_RUNNER_CONFIG={
            "DATABASE_URL": "postgresql://runner:pw@localhost:5432/sandbox_db",
            "READONLY_ROLE": "sql_arena_readonly",
            "STATEMENT_TIMEOUT_MS": 2500,
            "LOCK_TIMEOUT_MS": 500,
            "MAX_ROWS": 2,
        }
    )
    @patch("apps.sql_runner.executor.psycopg.connect")
    def test_isolated_execution_enforces_readonly_role_timeout_and_row_limit(
        self, mock_connect
    ) -> None:
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        mock_cur.description = [SimpleNamespace(name="id"), SimpleNamespace(name="amount")]
        mock_cur.fetchmany.return_value = [
            (1, Decimal("10.00")),
            (2, Decimal("12.50")),
            (3, Decimal("99.99")),  # exceeds MAX_ROWS=2 -> triggers truncated=True
        ]

        ds = SimpleNamespace(
            schema_sql="CREATE TABLE orders (id INT, amount NUMERIC);",
            seed_sql="INSERT INTO orders VALUES (1, 10.00);",
        )
        result = execute_isolated_sql(datasets=[ds], sql="SELECT id, amount FROM orders;")

        self.assertTrue(result.success)
        self.assertEqual(result.columns, ["id", "amount"])
        self.assertEqual(result.rows, [[1, 10], [2, 12.5]])
        self.assertEqual(result.row_count, 2)
        self.assertTrue(result.truncated)

        executed_sql_strings = [str(call.args[0]) for call in mock_cur.execute.call_args_list]
        self.assertIn("SET LOCAL TRANSACTION READ ONLY", executed_sql_strings)
        self.assertTrue(any("SET LOCAL ROLE" in s for s in executed_sql_strings))
        mock_conn.rollback.assert_called_once()


class OutputEvaluatorTests(SimpleTestCase):
    def test_unordered_comparison_preserves_duplicates_and_nulls(self) -> None:
        expected = {
            "columns": ["dept", "bonus"],
            "rows": [["Eng", 100], ["Eng", 100], ["Sales", None]],
        }
        # Same rows in different order, Decimal vs int, case-insensitive column name
        match_res = compare_query_outputs(
            actual_columns=["DEPT", "bonus"],
            actual_rows=[["Sales", None], ["Eng", Decimal("100.00")], ["Eng", 100.0]],
            expected_output=expected,
            order_matters=False,
        )
        self.assertTrue(match_res.is_match)

        # Missing duplicate row must fail
        dup_mismatch = compare_query_outputs(
            actual_columns=["dept", "bonus"],
            actual_rows=[["Sales", None], ["Eng", 100], ["Sales", None]],
            expected_output=expected,
            order_matters=False,
        )
        self.assertFalse(dup_mismatch.is_match)

        # NULL vs empty string or 0 must fail
        null_mismatch = compare_query_outputs(
            actual_columns=["dept", "bonus"],
            actual_rows=[["Eng", 100], ["Eng", 100], ["Sales", 0]],
            expected_output=expected,
            order_matters=False,
        )
        self.assertFalse(null_mismatch.is_match)

    def test_ordered_comparison_and_bool_vs_int(self) -> None:
        expected = {"columns": ["id", "flag"], "rows": [[1, True], [2, False]]}

        wrong_order = compare_query_outputs(
            actual_columns=["id", "flag"],
            actual_rows=[[2, False], [1, True]],
            expected_output=expected,
            order_matters=True,
        )
        self.assertFalse(wrong_order.is_match)

        bool_vs_int = compare_query_outputs(
            actual_columns=["id", "flag"],
            actual_rows=[[1, 1], [2, 0]],
            expected_output=expected,
            order_matters=True,
        )
        self.assertFalse(bool_vs_int.is_match)

    def test_all_or_nothing_and_extensible_partial_scoring(self) -> None:
        expected = {"columns": ["id"], "rows": [[1], [2]]}

        eval_ok = evaluate_query_result(
            actual_columns=["id"],
            actual_rows=[[2], [1]],
            expected_output=expected,
            max_marks=Decimal("10.00"),
            order_matters=False,
        )
        self.assertTrue(eval_ok.is_correct)
        self.assertEqual(eval_ok.marks_awarded, Decimal("10.00"))

        eval_fail = evaluate_query_result(
            actual_columns=["id"],
            actual_rows=[[1], [99]],
            expected_output=expected,
            max_marks=Decimal("10.00"),
            order_matters=False,
        )
        self.assertFalse(eval_fail.is_correct)
        self.assertEqual(eval_fail.marks_awarded, Decimal("0.00"))

        eval_partial = evaluate_query_result(
            actual_columns=["id"],
            actual_rows=[[1], [99]],
            expected_output=expected,
            max_marks=Decimal("10.00"),
            order_matters=False,
            strategy=HalfPartialStrategy(),
        )
        self.assertFalse(eval_partial.is_correct)
        self.assertEqual(eval_partial.marks_awarded, Decimal("5.00"))
