from datetime import timedelta
from decimal import Decimal
import io
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
import openpyxl

from apps.exams.models import Examination, Question, QuestionDataset
from apps.sql_runner.evaluator import ComparisonResult, EvaluationResult
from apps.sql_runner.executor import SqlExecutionResult

from .models import ExamAttempt, ExamResult, Participant, ParticipantAnswer
from .reporting import get_exam_ranked_results
from .services import re_evaluate_attempt_answers
from .utils import format_duration_seconds

User = get_user_model()


class AttemptModelTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="admin1",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.exam = Examination.objects.create(
            title="SQL Joins Test",
            duration_minutes=30,
            total_marks=Decimal("10.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        self.question = Question.objects.create(
            examination=self.exam,
            title="Employee Departments",
            description="List employees with department names.",
            marks=Decimal("10.00"),
            reference_sql="SELECT e.name, d.name FROM employees e JOIN departments d ON e.dept_id = d.id;",
        )
        self.participant = Participant.objects.create(
            full_name="  Arun   Kumar  ",
            session_key="sess-123",
        )

    def test_participant_normalizes_name(self) -> None:
        self.assertEqual(self.participant.full_name, "Arun Kumar")
        self.assertEqual(self.participant.normalized_name, "arun kumar")

    def test_unique_attempt_per_participant_and_exam(self) -> None:
        now = timezone.now()
        attempt = ExamAttempt.objects.create(
            examination=self.exam,
            participant=self.participant,
            started_at=now,
            expires_at=now + timedelta(minutes=30),
        )
        self.assertIsNotNone(attempt.attempt_uid)

        with self.assertRaises(IntegrityError):
            ExamAttempt.objects.create(
                examination=self.exam,
                participant=self.participant,
                started_at=now,
                expires_at=now + timedelta(minutes=30),
            )

    def test_answer_and_result_models(self) -> None:
        now = timezone.now()
        attempt = ExamAttempt.objects.create(
            examination=self.exam,
            participant=self.participant,
            started_at=now,
            expires_at=now + timedelta(minutes=30),
        )
        answer = ParticipantAnswer.objects.create(
            attempt=attempt,
            question=self.question,
            submitted_sql="SELECT 1;",
            is_correct=True,
            marks_awarded=Decimal("10.00"),
        )
        result = ExamResult.objects.create(
            attempt=attempt,
            examination=self.exam,
            participant=self.participant,
            total_marks=Decimal("10.00"),
            marks_obtained=Decimal("10.00"),
            percentage=Decimal("100.00"),
            correct_count=1,
            incorrect_count=0,
            completion_seconds=120,
        )
        self.assertEqual(answer.marks_awarded, Decimal("10.00"))
        self.assertEqual(attempt.result, result)


class ParticipantExamInterfaceAndTimerTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="examhost",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.exam = Examination.objects.create(
            title="PostgreSQL Live Assessment",
            description="Write SQL queries to answer all questions.",
            instructions="No external help.",
            duration_minutes=30,
            total_marks=Decimal("20.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        self.q1 = Question.objects.create(
            examination=self.exam,
            title="High Value Orders",
            description="Select orders above 500.",
            marks=Decimal("10.00"),
            display_order=1,
            reference_sql="SELECT SECRET_COL FROM orders WHERE amount > 500;",
            expected_output={"columns": ["id"], "rows": [[1]]},
        )
        QuestionDataset.objects.create(
            question=self.q1,
            schema_sql="CREATE TABLE orders (id INT, amount NUMERIC);",
            seed_sql="INSERT INTO orders VALUES (1, 600);",
            table_names=["orders"],
        )
        self.q2 = Question.objects.create(
            examination=self.exam,
            title="Order Count",
            description="Count total orders.",
            marks=Decimal("10.00"),
            display_order=2,
            reference_sql="SELECT COUNT(*) AS cnt FROM orders;",
            expected_output={"columns": ["cnt"], "rows": [[1]]},
        )

    def test_unpublished_exam_shows_unavailable(self) -> None:
        self.exam.status = Examination.Status.DRAFT
        self.exam.save(update_fields=["status"])

        resp = self.client.get(
            reverse("attempts:exam_entry", args=[self.exam.share_token])
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "not published yet")

    def test_start_resume_and_prevent_duplicate_attempts(self) -> None:
        entry_url = reverse("attempts:exam_entry", args=[self.exam.share_token])
        resp = self.client.post(entry_url, {"full_name": "Arun Kumar"})
        attempt = ExamAttempt.objects.get(examination=self.exam)
        self.assertRedirects(
            resp, reverse("attempts:workspace", args=[attempt.attempt_uid])
        )

        # Revisiting entry link resumes active attempt without resetting timer
        started_at = attempt.started_at
        expires_at = attempt.expires_at
        revisit = self.client.get(entry_url)
        self.assertRedirects(
            revisit, reverse("attempts:workspace", args=[attempt.attempt_uid])
        )
        attempt.refresh_from_db()
        self.assertEqual(attempt.started_at, started_at)
        self.assertEqual(attempt.expires_at, expires_at)

        # Different browser with the exact same name is rejected
        other_client = Client()
        dup_name_resp = other_client.post(entry_url, {"full_name": "arun  kumar"})
        self.assertEqual(dup_name_resp.status_code, 200)
        self.assertContains(dup_name_resp, "already exists")

        # Another session cannot hijack Arun's workspace
        hijack = other_client.get(
            reverse("attempts:workspace", args=[attempt.attempt_uid])
        )
        self.assertEqual(hijack.status_code, 403)

    @patch("apps.attempts.services.evaluate_participant_submission")
    @patch("apps.attempts.services.execute_participant_query")
    def test_workspace_does_not_leak_reference_or_expected_output(
        self, mock_exec, mock_eval
    ) -> None:
        self.client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Priya"},
        )
        attempt = ExamAttempt.objects.get(examination=self.exam)

        workspace = self.client.get(
            reverse("attempts:workspace", args=[attempt.attempt_uid])
        )
        self.assertEqual(workspace.status_code, 200)
        self.assertContains(workspace, "Priya")
        self.assertContains(workspace, "Question 1 of 2")
        self.assertNotContains(workspace, "SECRET_COL")

        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["id"],
            rows=[[1]],
            row_count=1,
            execution_time_ms=5,
        )
        exec_resp = self.client.post(
            reverse("attempts:execute_query", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "SELECT id FROM orders;"}),
            content_type="application/json",
        )
        self.assertEqual(exec_resp.status_code, 200)
        self.assertEqual(exec_resp.json()["rows"], [[1]])

        mock_eval.return_value = (
            mock_exec.return_value,
            EvaluationResult(
                is_correct=True,
                marks_awarded=Decimal("10.00"),
                max_marks=Decimal("10.00"),
                comparison=ComparisonResult(is_match=True),
            ),
        )
        sub_resp = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "SELECT id FROM orders WHERE amount > 500;"}),
            content_type="application/json",
        )
        self.assertEqual(sub_resp.status_code, 200)
        sub_json = sub_resp.json()
        self.assertTrue(sub_json["saved"])
        self.assertNotIn("is_correct", sub_json)
        self.assertNotIn("marks_awarded", sub_json)
        self.assertNotIn("expected_output", sub_json)

        finish_resp = self.client.post(
            reverse("attempts:finish_exam", args=[attempt.attempt_uid])
        )
        self.assertRedirects(
            finish_resp, reverse("attempts:result", args=[attempt.attempt_uid])
        )
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, ExamAttempt.Status.SUBMITTED)
        self.assertEqual(attempt.result.marks_obtained, Decimal("10.00"))
        self.assertEqual(attempt.result.correct_count, 1)
        self.assertEqual(attempt.result.incorrect_count, 1)

    def test_expired_attempt_auto_submits_and_blocks_late_submission(self) -> None:
        self.client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Kumar"},
        )
        attempt = ExamAttempt.objects.get(examination=self.exam)
        # Simulate expired server deadline
        attempt.expires_at = timezone.now() - timedelta(seconds=5)
        attempt.save(update_fields=["expires_at"])

        late_submit = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "SELECT 1;"}),
            content_type="application/json",
        )
        self.assertEqual(late_submit.status_code, 403)
        self.assertTrue(late_submit.json()["expired"])

        attempt.refresh_from_db()
        self.assertEqual(attempt.status, ExamAttempt.Status.TIMED_OUT)
        self.assertTrue(hasattr(attempt, "result"))


class AutomaticEvaluationAndResultPhase6Tests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="grader_admin",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.exam = Examination.objects.create(
            title="Automatic Grading SQL Exam",
            duration_minutes=45,
            total_marks=Decimal("20.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        self.q1 = Question.objects.create(
            examination=self.exam,
            title="Sorted Customer Spend",
            description="Return customer_id and total spend.",
            marks=Decimal("10.00"),
            display_order=1,
            order_matters=True,
            reference_sql="SELECT customer_id, total FROM spend ORDER BY total DESC;",
            expected_output={
                "columns": ["customer_id", "total"],
                "rows": [[2, 250.5], [1, 100]],
            },
        )
        QuestionDataset.objects.create(
            question=self.q1,
            schema_sql="CREATE TABLE spend (customer_id INT, total NUMERIC);",
            table_names=["spend"],
        )
        self.q2 = Question.objects.create(
            examination=self.exam,
            title="Distinct Tags",
            description="Return tags.",
            marks=Decimal("10.00"),
            display_order=2,
            order_matters=False,
            reference_sql="SELECT tag FROM tags;",
            expected_output={"columns": ["tag"], "rows": [["sql"], ["sql"], [None]]},
        )
        QuestionDataset.objects.create(
            question=self.q2,
            schema_sql="CREATE TABLE tags (tag TEXT);",
            table_names=["tags"],
        )

    def test_format_duration_seconds(self) -> None:
        self.assertEqual(format_duration_seconds(45), "45s")
        self.assertEqual(format_duration_seconds(125), "2m 05s")
        self.assertEqual(format_duration_seconds(3665), "1h 01m 05s")

    @patch("apps.sql_runner.services.execute_isolated_sql")
    def test_multiple_executions_resubmission_and_result_page(self, mock_exec) -> None:
        self.client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Meera"},
        )
        attempt = ExamAttempt.objects.get(examination=self.exam)

        # 1. Execute q1 multiple times before submitting
        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["customer_id", "total"],
            rows=[[1, 100], [2, 250.5]],  # wrong row order for order_matters=True
            row_count=2,
            execution_time_ms=4,
        )
        exec_resp = self.client.post(
            reverse("attempts:execute_query", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "SELECT customer_id, total FROM spend;"}),
            content_type="application/json",
        )
        self.assertEqual(exec_resp.status_code, 200)

        # 2. Submit wrong-ordered query -> saved with 0 marks
        sub1 = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "SELECT customer_id, total FROM spend;"}),
            content_type="application/json",
        )
        self.assertEqual(sub1.status_code, 200)
        ans1 = ParticipantAnswer.objects.get(attempt=attempt, question=self.q1)
        self.assertFalse(ans1.is_correct)
        self.assertEqual(ans1.marks_awarded, Decimal("0.00"))

        # 3. Blank submit is rejected with 400 and does NOT overwrite saved answer
        blank_sub = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps({"sql": "   "}),
            content_type="application/json",
        )
        self.assertEqual(blank_sub.status_code, 400)
        self.assertFalse(blank_sub.json()["saved"])
        ans1.refresh_from_db()
        self.assertEqual(ans1.submitted_sql, "SELECT customer_id, total FROM spend;")

        # 4. Re-submit q1 with correct ordering -> updates to 10.00 marks
        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["customer_id", "total"],
            rows=[[2, 250.5], [1, 100]],
            row_count=2,
            execution_time_ms=6,
        )
        sub2 = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.q1.pk]),
            data=json.dumps(
                {"sql": "SELECT customer_id, total FROM spend ORDER BY total DESC;"}
            ),
            content_type="application/json",
        )
        self.assertEqual(sub2.status_code, 200)
        ans1.refresh_from_db()
        self.assertTrue(ans1.is_correct)
        self.assertEqual(ans1.marks_awarded, Decimal("10.00"))

        # 5. Finish exam without answering q2 -> 10/20 (50.00%), 1 correct, 1 incorrect
        self.client.post(reverse("attempts:finish_exam", args=[attempt.attempt_uid]))
        result_resp = self.client.get(
            reverse("attempts:result", args=[attempt.attempt_uid])
        )
        self.assertEqual(result_resp.status_code, 200)
        self.assertContains(result_resp, "Meera")
        self.assertContains(result_resp, "Automatic Grading SQL Exam")
        self.assertContains(result_resp, "10.00")
        self.assertContains(result_resp, "20.00")
        self.assertContains(result_resp, "50.00%")
        self.assertContains(result_resp, "Not Answered")

    def test_re_evaluate_attempt_answers_updates_result(self) -> None:
        participant = Participant.objects.create(full_name="Ravi")
        now = timezone.now()
        attempt = ExamAttempt.objects.create(
            examination=self.exam,
            participant=participant,
            status=ExamAttempt.Status.SUBMITTED,
            started_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(minutes=40),
            completed_at=now,
        )
        ParticipantAnswer.objects.create(
            attempt=attempt,
            question=self.q1,
            submitted_sql="SELECT customer_id, total FROM spend;",
            actual_output={
                "columns": ["customer_id", "total"],
                "rows": [[1, 100], [2, 250.5]],
            },
            is_correct=False,
            marks_awarded=Decimal("0.00"),
        )
        # Admin decides row order does not matter for q1
        self.q1.order_matters = False
        self.q1.save(update_fields=["order_matters"])

        updated_result = re_evaluate_attempt_answers(attempt=attempt)
        self.assertEqual(updated_result.marks_obtained, Decimal("10.00"))
        self.assertEqual(updated_result.correct_count, 1)
        self.assertEqual(updated_result.percentage, Decimal("50.00"))


class LeaderboardAndAdminReportsPhase7Tests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="report_admin",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.non_admin = User.objects.create_user(
            username="regular_viewer",
            password="StrongPassword123!",
            is_exam_admin=False,
        )
        self.exam = Examination.objects.create(
            title="Final SQL Challenge",
            duration_minutes=60,
            total_marks=Decimal("100.00"),
            status=Examination.Status.PUBLISHED,
            results_released=False,
            created_by=self.admin,
        )
        self.q1 = Question.objects.create(
            examination=self.exam,
            title="Customer Revenue",
            description="Compute revenue.",
            marks=Decimal("100.00"),
            display_order=1,
            reference_sql="SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id;",
        )

        now = timezone.now()
        # Arun: 90/100 in 600s
        p_arun = Participant.objects.create(full_name="Arun")
        self.a_arun = ExamAttempt.objects.create(
            examination=self.exam,
            participant=p_arun,
            status=ExamAttempt.Status.SUBMITTED,
            started_at=now - timedelta(seconds=600),
            expires_at=now + timedelta(minutes=50),
            completed_at=now,
        )
        ExamResult.objects.create(
            attempt=self.a_arun,
            examination=self.exam,
            participant=p_arun,
            total_marks=Decimal("100.00"),
            marks_obtained=Decimal("90.00"),
            percentage=Decimal("90.00"),
            correct_count=1,
            incorrect_count=0,
            completion_seconds=600,
        )
        ParticipantAnswer.objects.create(
            attempt=self.a_arun,
            question=self.q1,
            submitted_sql="SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id;",
            is_correct=True,
            marks_awarded=Decimal("90.00"),
            execution_time_ms=8,
        )

        # Priya: 90/100 in 300s (tie-breaker should place Priya #1 ahead of Arun #2)
        p_priya = Participant.objects.create(full_name="Priya")
        self.a_priya = ExamAttempt.objects.create(
            examination=self.exam,
            participant=p_priya,
            status=ExamAttempt.Status.SUBMITTED,
            started_at=now - timedelta(seconds=300),
            expires_at=now + timedelta(minutes=55),
            completed_at=now,
        )
        ExamResult.objects.create(
            attempt=self.a_priya,
            examination=self.exam,
            participant=p_priya,
            total_marks=Decimal("100.00"),
            marks_obtained=Decimal("90.00"),
            percentage=Decimal("90.00"),
            correct_count=1,
            incorrect_count=0,
            completion_seconds=300,
        )

        # Kumar: 75/100 in 200s (#3)
        p_kumar = Participant.objects.create(full_name="=Kumar")  # also tests formula escaping
        self.a_kumar = ExamAttempt.objects.create(
            examination=self.exam,
            participant=p_kumar,
            status=ExamAttempt.Status.TIMED_OUT,
            started_at=now - timedelta(seconds=200),
            expires_at=now,
            completed_at=now,
        )
        ExamResult.objects.create(
            attempt=self.a_kumar,
            examination=self.exam,
            participant=p_kumar,
            total_marks=Decimal("100.00"),
            marks_obtained=Decimal("75.00"),
            percentage=Decimal("75.00"),
            correct_count=0,
            incorrect_count=1,
            completion_seconds=200,
        )

        # In-progress participant (no rank yet, still listed)
        p_active = Participant.objects.create(full_name="Deepak")
        ExamAttempt.objects.create(
            examination=self.exam,
            participant=p_active,
            status=ExamAttempt.Status.IN_PROGRESS,
            started_at=now,
            expires_at=now + timedelta(minutes=59),
        )

    def test_ranking_tie_breaker_and_all_participants_included(self) -> None:
        ranked = get_exam_ranked_results(self.exam)
        self.assertEqual(len(ranked), 4)
        self.assertEqual(ranked[0]["participant_name"], "Priya")
        self.assertEqual(ranked[0]["rank"], 1)
        self.assertEqual(ranked[1]["participant_name"], "Arun")
        self.assertEqual(ranked[1]["rank"], 2)
        self.assertEqual(ranked[2]["participant_name"], "=Kumar")
        self.assertEqual(ranked[2]["rank"], 3)
        self.assertEqual(ranked[3]["participant_name"], "Deepak")
        self.assertIsNone(ranked[3]["rank"])

    def test_participant_leaderboard_visibility_rules(self) -> None:
        lb_url = reverse("attempts:leaderboard", args=[self.exam.share_token])

        # Hidden while published and not released
        resp_hidden = self.client.get(lb_url)
        self.assertEqual(resp_hidden.status_code, 200)
        self.assertContains(resp_hidden, "Leaderboard Not Released Yet")
        self.assertNotContains(resp_hidden, "Priya")

        # Visible to admin even before release
        self.client.force_login(self.admin)
        resp_admin = self.client.get(lb_url)
        self.assertContains(resp_admin, "Priya")
        self.client.logout()

        # Admin releases results -> visible to participants
        self.client.force_login(self.admin)
        self.client.post(
            reverse("exams:exam_toggle_results_release", args=[self.exam.pk])
        )
        self.client.logout()

        resp_visible = self.client.get(lb_url)
        self.assertEqual(resp_visible.status_code, 200)
        self.assertContains(resp_visible, "Priya")
        self.assertContains(resp_visible, "90/100")

    def test_admin_results_answer_inspection_and_csv_excel_exports(self) -> None:
        self.client.force_login(self.admin)

        results_resp = self.client.get(
            reverse("exams:exam_results", args=[self.exam.pk])
        )
        self.assertEqual(results_resp.status_code, 200)
        self.assertContains(results_resp, "Priya")
        self.assertContains(results_resp, "Arun")
        self.assertContains(results_resp, "Deepak")

        lb_resp = self.client.get(
            reverse("exams:exam_leaderboard", args=[self.exam.pk])
        )
        self.assertEqual(lb_resp.status_code, 200)
        self.assertContains(lb_resp, "Official Rankings")

        detail_resp = self.client.get(
            reverse(
                "exams:attempt_detail",
                args=[self.exam.pk, self.a_arun.attempt_uid],
            )
        )
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(
            detail_resp,
            "SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id;",
        )

        # CSV export
        csv_resp = self.client.get(
            reverse("exams:exam_results_export", args=[self.exam.pk]),
            {"format": "csv"},
        )
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        csv_text = csv_resp.content.decode("utf-8-sig")
        self.assertIn("Priya", csv_text)
        self.assertIn("'=Kumar", csv_text)  # formula injection neutralized

        # Excel (.xlsx) export
        xlsx_resp = self.client.get(
            reverse("exams:exam_results_export", args=[self.exam.pk]),
            {"format": "xlsx"},
        )
        self.assertEqual(xlsx_resp.status_code, 200)
        self.assertIn("spreadsheetml.sheet", xlsx_resp["Content-Type"])
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        self.assertEqual(rows[0][0], "Rank")
        self.assertEqual(rows[1][1], "Priya")
        self.assertEqual(rows[2][1], "Arun")
        self.assertEqual(rows[3][1], "'=Kumar")

    def test_non_admin_forbidden_from_admin_reports_and_exports(self) -> None:
        self.client.force_login(self.non_admin)
        for url in [
            reverse("exams:exam_results", args=[self.exam.pk]),
            reverse("exams:exam_leaderboard", args=[self.exam.pk]),
            reverse("exams:exam_results_export", args=[self.exam.pk]),
            reverse(
                "exams:attempt_detail",
                args=[self.exam.pk, self.a_arun.attempt_uid],
            ),
        ]:
            self.assertEqual(self.client.get(url).status_code, 403)
