from decimal import Decimal
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.exams.models import Examination, Question, QuestionDataset
from apps.sql_runner.executor import SqlExecutionResult

from .models import ExamAttempt, ParticipantAnswer

User = get_user_model()


class SecurityAndEndToEndTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="sec_admin",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.exam = Examination.objects.create(
            title="Security Audit SQL Exam",
            description="End-to-end security verification.",
            duration_minutes=30,
            total_marks=Decimal("10.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        self.question = Question.objects.create(
            examination=self.exam,
            title="Top Department",
            description="Find top department.",
            marks=Decimal("10.00"),
            display_order=1,
            reference_sql="SELECT SECRET_REFERENCE_MARKER FROM dept;",
            expected_output={"columns": ["SECRET_EXPECTED_COL"], "rows": [["Engineering"]]},
        )
        QuestionDataset.objects.create(
            question=self.question,
            schema_sql="CREATE TABLE dept (name TEXT);",
            table_names=["dept"],
        )

    def test_csrf_enforced_on_post_endpoints(self) -> None:
        csrf_client = Client(enforce_csrf_checks=True)
        resp = csrf_client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Attacker"},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("apps.sql_runner.services.execute_isolated_sql")
    def test_cannot_tamper_marks_from_browser_payload(self, mock_exec) -> None:
        self.client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Tamper Tester"},
        )
        attempt = ExamAttempt.objects.get(examination=self.exam)

        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["wrong_col"],
            rows=[["Sales"]],
            row_count=1,
            execution_time_ms=3,
        )

        # Client attempts to inject marks_awarded and is_correct in JSON body
        resp = self.client.post(
            reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.question.pk]),
            data=json.dumps(
                {
                    "sql": "SELECT name AS wrong_col FROM dept;",
                    "marks_awarded": 999,
                    "is_correct": True,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        answer = ParticipantAnswer.objects.get(attempt=attempt, question=self.question)
        self.assertFalse(answer.is_correct)
        self.assertEqual(answer.marks_awarded, Decimal("0.00"))

    @patch("apps.sql_runner.services.execute_isolated_sql")
    def test_reference_sql_and_expected_output_stay_private(self, mock_exec) -> None:
        self.client.post(
            reverse("attempts:exam_entry", args=[self.exam.share_token]),
            {"full_name": "Privacy Checker"},
        )
        attempt = ExamAttempt.objects.get(examination=self.exam)

        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["name"],
            rows=[["Engineering"]],
            row_count=1,
            execution_time_ms=4,
        )

        pages = [
            self.client.get(reverse("attempts:workspace", args=[attempt.attempt_uid])),
            self.client.post(
                reverse("attempts:execute_query", args=[attempt.attempt_uid, self.question.pk]),
                data=json.dumps({"sql": "SELECT name FROM dept;"}),
                content_type="application/json",
            ),
            self.client.post(
                reverse("attempts:submit_answer", args=[attempt.attempt_uid, self.question.pk]),
                data=json.dumps({"sql": "SELECT name FROM dept;"}),
                content_type="application/json",
            ),
        ]
        for response in pages:
            body = response.content.decode("utf-8")
            self.assertNotIn("SECRET_REFERENCE_MARKER", body)
            self.assertNotIn("SECRET_EXPECTED_COL", body)

        self.client.post(reverse("attempts:finish_exam", args=[attempt.attempt_uid]))
        result_page = self.client.get(
            reverse("attempts:result", args=[attempt.attempt_uid])
        )
        self.assertNotIn("SECRET_REFERENCE_MARKER", result_page.content.decode("utf-8"))
        self.assertNotIn("SECRET_EXPECTED_COL", result_page.content.decode("utf-8"))

    def test_close_exam_prevents_new_attempts_and_opens_leaderboard(self) -> None:
        self.client.force_login(self.admin)
        close_resp = self.client.post(
            reverse("exams:exam_close", args=[self.exam.pk])
        )
        self.assertRedirects(close_resp, reverse("exams:exam_detail", args=[self.exam.pk]))
        self.client.logout()

        # New participant cannot start closed exam
        entry_resp = self.client.get(
            reverse("attempts:exam_entry", args=[self.exam.share_token])
        )
        self.assertEqual(entry_resp.status_code, 200)
        self.assertContains(entry_resp, "closed")
        self.assertContains(entry_resp, "View Leaderboard")

        # Leaderboard is now accessible
        lb_resp = self.client.get(
            reverse("attempts:leaderboard", args=[self.exam.share_token])
        )
        self.assertEqual(lb_resp.status_code, 200)
        self.assertNotContains(lb_resp, "Leaderboard Not Released Yet")

    def test_custom_404_rendered_for_unknown_route(self) -> None:
        resp = self.client.get("/non-existent-sql-arena-route/")
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "Page Not Found", status_code=404)
