from datetime import timedelta
from decimal import Decimal
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.attempts.models import ExamAttempt, ExamResult, Participant
from apps.sql_runner.services import SqlExecutionResult

from .models import Examination, Question, QuestionDataset
from .services import get_dashboard_metrics
from .utils import extract_table_names, validate_expected_output_payload

User = get_user_model()


class ExamModelTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="instructor",
            password="StrongPassword123!",
            is_exam_admin=True,
        )

    def test_examination_question_and_dataset_relationships(self) -> None:
        exam = Examination.objects.create(
            title="PostgreSQL Fundamentals",
            description="Practice SELECT and JOIN queries.",
            duration_minutes=45,
            total_marks=Decimal("20.00"),
            status=Examination.Status.DRAFT,
            created_by=self.admin,
        )
        question = Question.objects.create(
            examination=exam,
            title="Top Customers",
            description="Return customers with total spend > 100.",
            marks=Decimal("10.00"),
            display_order=1,
            order_matters=True,
            reference_sql="SELECT customer_id FROM orders GROUP BY customer_id HAVING SUM(amount) > 100 ORDER BY customer_id;",
            expected_output={"columns": ["customer_id"], "rows": [[1], [3]]},
        )
        dataset = QuestionDataset.objects.create(
            question=question,
            schema_sql="CREATE TABLE orders (id INT, customer_id INT, amount NUMERIC);",
            seed_sql="INSERT INTO orders VALUES (1, 1, 150);",
            table_names=["orders"],
        )

        self.assertIsNotNone(exam.share_token)
        self.assertEqual(exam.questions.count(), 1)
        self.assertEqual(question.datasets.first(), dataset)

    def test_end_time_must_be_after_start_time(self) -> None:
        now = timezone.now()
        exam = Examination(
            title="Invalid Window",
            duration_minutes=30,
            start_time=now,
            end_time=now - timedelta(minutes=5),
            created_by=self.admin,
        )
        with self.assertRaises(ValidationError):
            exam.full_clean()


class AdminExaminationManagementTests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="admin_user",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.non_admin = User.objects.create_user(
            username="student_user",
            password="StrongPassword123!",
            is_exam_admin=False,
        )
        self.client.force_login(self.admin)

    def test_dashboard_metrics_aggregation(self) -> None:
        exam1 = Examination.objects.create(
            title="Exam 1",
            duration_minutes=30,
            total_marks=Decimal("100.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        Examination.objects.create(
            title="Exam 2",
            duration_minutes=45,
            total_marks=Decimal("50.00"),
            status=Examination.Status.DRAFT,
            created_by=self.admin,
        )
        p1 = Participant.objects.create(full_name="Arun")
        p2 = Participant.objects.create(full_name="Priya")
        now = timezone.now()
        a1 = ExamAttempt.objects.create(
            examination=exam1,
            participant=p1,
            status=ExamAttempt.Status.SUBMITTED,
            started_at=now,
            expires_at=now + timedelta(minutes=30),
            completed_at=now + timedelta(minutes=10),
        )
        ExamAttempt.objects.create(
            examination=exam1,
            participant=p2,
            status=ExamAttempt.Status.IN_PROGRESS,
            started_at=now,
            expires_at=now + timedelta(minutes=30),
        )
        ExamResult.objects.create(
            attempt=a1,
            examination=exam1,
            participant=p1,
            total_marks=Decimal("100.00"),
            marks_obtained=Decimal("85.00"),
            percentage=Decimal("85.00"),
            correct_count=4,
            incorrect_count=1,
            completion_seconds=600,
        )

        metrics = get_dashboard_metrics()
        self.assertEqual(metrics["total_examinations"], 2)
        self.assertEqual(metrics["published_examinations"], 1)
        self.assertEqual(metrics["total_participants"], 2)
        self.assertEqual(metrics["completed_examinations"], 1)
        self.assertEqual(metrics["average_marks"], Decimal("85.00"))

        response = self.client.get(reverse("exams:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Exam 1")

    def test_create_edit_publish_filter_and_delete_examination(self) -> None:
        create_resp = self.client.post(
            reverse("exams:exam_create"),
            {
                "title": "Joins & Aggregations",
                "description": "Test SQL aggregation skills.",
                "instructions": "No external tools.",
                "duration_minutes": 60,
                "total_marks": "100.00",
                "status": Examination.Status.DRAFT,
            },
        )
        exam = Examination.objects.get(title="Joins & Aggregations")
        self.assertRedirects(create_resp, reverse("exams:exam_detail", args=[exam.pk]))

        # Edit examination
        edit_resp = self.client.post(
            reverse("exams:exam_edit", args=[exam.pk]),
            {
                "title": "Joins & Aggregations v2",
                "description": "Updated description",
                "instructions": "Read carefully.",
                "duration_minutes": 45,
                "total_marks": "100.00",
                "status": Examination.Status.DRAFT,
                "results_released": True,
            },
        )
        self.assertRedirects(edit_resp, reverse("exams:exam_detail", args=[exam.pk]))
        exam.refresh_from_db()
        self.assertEqual(exam.title, "Joins & Aggregations v2")
        self.assertEqual(exam.duration_minutes, 45)
        self.assertTrue(exam.results_released)

        # Toggle publish -> Published
        pub_resp = self.client.post(
            reverse("exams:exam_toggle_publish", args=[exam.pk])
        )
        self.assertRedirects(pub_resp, reverse("exams:exam_detail", args=[exam.pk]))
        exam.refresh_from_db()
        self.assertEqual(exam.status, Examination.Status.PUBLISHED)

        # List search & status filter
        list_resp = self.client.get(
            reverse("exams:exam_list"),
            {"q": "v2", "status": "published"},
        )
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "Joins &amp; Aggregations v2")

        # Toggle publish -> Draft
        self.client.post(reverse("exams:exam_toggle_publish", args=[exam.pk]))
        exam.refresh_from_db()
        self.assertEqual(exam.status, Examination.Status.DRAFT)

        # Delete exam
        del_resp = self.client.post(reverse("exams:exam_delete", args=[exam.pk]))
        self.assertRedirects(del_resp, reverse("exams:exam_list"))
        self.assertFalse(Examination.objects.filter(pk=exam.pk).exists())

    def test_cannot_delete_exam_with_attempts(self) -> None:
        exam = Examination.objects.create(
            title="Active Exam",
            duration_minutes=30,
            total_marks=Decimal("50.00"),
            status=Examination.Status.PUBLISHED,
            created_by=self.admin,
        )
        participant = Participant.objects.create(full_name="Kumar")
        now = timezone.now()
        ExamAttempt.objects.create(
            examination=exam,
            participant=participant,
            started_at=now,
            expires_at=now + timedelta(minutes=30),
        )

        resp = self.client.post(reverse("exams:exam_delete", args=[exam.pk]))
        self.assertRedirects(resp, reverse("exams:exam_detail", args=[exam.pk]))
        self.assertTrue(Examination.objects.filter(pk=exam.pk).exists())

    def test_non_admin_forbidden_from_exam_management(self) -> None:
        self.client.force_login(self.non_admin)
        for url_name in ("exams:dashboard", "exams:exam_list", "exams:exam_create"):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 403)


class QuestionManagementPhase3Tests(TestCase):
    def setUp(self) -> None:
        self.admin = User.objects.create_user(
            username="qadmin",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.non_admin = User.objects.create_user(
            username="qstudent",
            password="StrongPassword123!",
            is_exam_admin=False,
        )
        self.exam = Examination.objects.create(
            title="Multi-table SQL Exam",
            duration_minutes=45,
            total_marks=Decimal("30.00"),
            status=Examination.Status.DRAFT,
            created_by=self.admin,
        )
        self.client.force_login(self.admin)

    def test_extract_table_names_and_expected_output_validation(self) -> None:
        ddl = """
        CREATE TABLE IF NOT EXISTS departments (id INT PRIMARY KEY, name TEXT);
        CREATE TABLE "employees" (id INT PRIMARY KEY, dept_id INT, salary NUMERIC);
        """
        self.assertEqual(extract_table_names(ddl), ["departments", "employees"])

        valid = validate_expected_output_payload(
            '{"columns": ["dept", "cnt"], "rows": [["Eng", 3]]}'
        )
        self.assertEqual(valid, {"columns": ["dept", "cnt"], "rows": [["Eng", 3]]})

        with self.assertRaises(ValueError):
            validate_expected_output_payload('{"columns": ["a"], "rows": [[1, 2]]}')

    def test_create_edit_reorder_and_delete_questions_with_datasets(self) -> None:
        create_url = reverse("exams:question_create", args=[self.exam.pk])
        resp = self.client.post(
            create_url,
            {
                "title": "Department Headcount",
                "description": "Count employees per department.",
                "dialect": "postgresql",
                "marks": "10.00",
                "display_order": 1,
                "order_matters": "on",
                "reference_sql": "SELECT d.name, COUNT(e.id) FROM departments d JOIN employees e ON d.id = e.dept_id GROUP BY d.name ORDER BY d.name;",
                "expected_output_json": '{"columns": ["name", "count"], "rows": [["Eng", 2]]}',
                "datasets-TOTAL_FORMS": "2",
                "datasets-INITIAL_FORMS": "0",
                "datasets-MIN_NUM_FORMS": "0",
                "datasets-MAX_NUM_FORMS": "1000",
                "datasets-0-schema_sql": "CREATE TABLE departments (id INT PRIMARY KEY, name TEXT);",
                "datasets-0-seed_sql": "INSERT INTO departments VALUES (1, 'Eng');",
                "datasets-0-display_order": "1",
                "datasets-1-schema_sql": "CREATE TABLE employees (id INT PRIMARY KEY, dept_id INT);",
                "datasets-1-seed_sql": "INSERT INTO employees VALUES (1, 1), (2, 1);",
                "datasets-1-display_order": "2",
                "save_action": "save",
            },
        )
        self.assertRedirects(resp, reverse("exams:exam_detail", args=[self.exam.pk]))

        q1 = Question.objects.get(examination=self.exam, title="Department Headcount")
        self.assertEqual(q1.datasets.count(), 2)
        self.assertEqual(q1.datasets.first().table_names, ["departments"])
        self.assertEqual(q1.datasets.last().table_names, ["employees"])

        # Add second question
        q2 = Question.objects.create(
            examination=self.exam,
            title="Highest Paid",
            description="Find max salary.",
            marks=Decimal("20.00"),
            display_order=2,
            reference_sql="SELECT MAX(salary) FROM employees;",
        )
        QuestionDataset.objects.create(
            question=q2,
            schema_sql="CREATE TABLE employees (id INT, salary INT);",
            table_names=["employees"],
        )

        # Move q2 up
        move_resp = self.client.post(
            reverse("exams:question_move", args=[self.exam.pk, q2.pk, "up"])
        )
        self.assertRedirects(move_resp, reverse("exams:exam_detail", args=[self.exam.pk]))
        q1.refresh_from_db()
        q2.refresh_from_db()
        self.assertEqual(q2.display_order, 1)
        self.assertEqual(q1.display_order, 2)

        # AJAX reorder back to [q1, q2]
        reorder_resp = self.client.post(
            reverse("exams:question_reorder", args=[self.exam.pk]),
            data=json.dumps({"ordered_ids": [q1.pk, q2.pk]}),
            content_type="application/json",
        )
        self.assertEqual(reorder_resp.status_code, 200)
        q1.refresh_from_db()
        q2.refresh_from_db()
        self.assertEqual(q1.display_order, 1)
        self.assertEqual(q2.display_order, 2)

        # Edit q1
        ds_first = q1.datasets.first()
        ds_second = q1.datasets.last()
        edit_resp = self.client.post(
            reverse("exams:question_edit", args=[self.exam.pk, q1.pk]),
            {
                "title": "Department Headcount Updated",
                "description": "Updated problem.",
                "dialect": "postgresql",
                "marks": "15.00",
                "display_order": 1,
                "reference_sql": q1.reference_sql,
                "expected_output_json": "",
                "datasets-TOTAL_FORMS": "2",
                "datasets-INITIAL_FORMS": "2",
                "datasets-MIN_NUM_FORMS": "0",
                "datasets-MAX_NUM_FORMS": "1000",
                "datasets-0-id": str(ds_first.pk),
                "datasets-0-question": str(q1.pk),
                "datasets-0-schema_sql": ds_first.schema_sql,
                "datasets-0-seed_sql": ds_first.seed_sql,
                "datasets-0-display_order": "1",
                "datasets-1-id": str(ds_second.pk),
                "datasets-1-question": str(q1.pk),
                "datasets-1-schema_sql": ds_second.schema_sql,
                "datasets-1-seed_sql": ds_second.seed_sql,
                "datasets-1-display_order": "2",
                "save_action": "save_and_preview",
            },
        )
        self.assertRedirects(
            edit_resp, reverse("exams:question_preview", args=[self.exam.pk, q1.pk])
        )
        q1.refresh_from_db()
        self.assertEqual(q1.title, "Department Headcount Updated")
        self.assertEqual(q1.marks, Decimal("15.00"))

        # Delete q1 and verify q2 re-sequences to display_order=1
        del_resp = self.client.post(
            reverse("exams:question_delete", args=[self.exam.pk, q1.pk])
        )
        self.assertRedirects(del_resp, reverse("exams:exam_detail", args=[self.exam.pk]))
        q2.refresh_from_db()
        self.assertEqual(q2.display_order, 1)

    @patch("apps.exams.views.execute_admin_preview_query")
    def test_question_preview_test_query_and_save_expected_output(self, mock_exec) -> None:
        question = Question.objects.create(
            examination=self.exam,
            title="Active Users",
            description="Select active users.",
            marks=Decimal("10.00"),
            reference_sql="SELECT id, username FROM users WHERE active = TRUE;",
        )
        QuestionDataset.objects.create(
            question=question,
            schema_sql="CREATE TABLE users (id INT, username TEXT, active BOOLEAN);",
            seed_sql="INSERT INTO users VALUES (1, 'arun', TRUE);",
            table_names=["users"],
        )

        preview_resp = self.client.get(
            reverse("exams:question_preview", args=[self.exam.pk, question.pk])
        )
        self.assertEqual(preview_resp.status_code, 200)
        self.assertContains(preview_resp, "Interactive SQL Test Runner")

        mock_exec.return_value = SqlExecutionResult(
            success=True,
            columns=["id", "username"],
            rows=[[1, "arun"]],
            row_count=1,
            execution_time_ms=4,
        )
        test_resp = self.client.post(
            reverse("exams:question_test_query", args=[self.exam.pk, question.pk]),
            data=json.dumps({"sql": question.reference_sql}),
            content_type="application/json",
        )
        self.assertEqual(test_resp.status_code, 200)
        self.assertEqual(test_resp.json()["rows"], [[1, "arun"]])

        save_exp_resp = self.client.post(
            reverse(
                "exams:question_save_expected_output", args=[self.exam.pk, question.pk]
            ),
            data=json.dumps({"columns": ["id", "username"], "rows": [[1, "arun"]]}),
            content_type="application/json",
        )
        self.assertEqual(save_exp_resp.status_code, 200)
        question.refresh_from_db()
        self.assertEqual(
            question.expected_output,
            {"columns": ["id", "username"], "rows": [[1, "arun"]]},
        )

    def test_non_admin_cannot_access_question_endpoints(self) -> None:
        question = Question.objects.create(
            examination=self.exam,
            title="Private Question",
            description="Hidden.",
            marks=Decimal("10.00"),
            reference_sql="SELECT 1;",
        )
        self.client.force_login(self.non_admin)
        for url in [
            reverse("exams:question_create", args=[self.exam.pk]),
            reverse("exams:question_edit", args=[self.exam.pk, question.pk]),
            reverse("exams:question_preview", args=[self.exam.pk, question.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 403)
