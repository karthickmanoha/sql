import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

User = get_user_model()


class AdminAuthenticationTests(TestCase):
    def setUp(self) -> None:
        self.admin_user = User.objects.create_user(
            username="examadmin",
            password="StrongPassword123!",
            is_exam_admin=True,
        )
        self.regular_user = User.objects.create_user(
            username="regularuser",
            password="StrongPassword123!",
            is_exam_admin=False,
        )

    def test_dashboard_requires_login(self) -> None:
        response = self.client.get(reverse("exams:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

    def test_admin_can_login_and_access_dashboard(self) -> None:
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "examadmin", "password": "StrongPassword123!"},
        )
        self.assertRedirects(response, reverse("exams:dashboard"))

        dashboard = self.client.get(reverse("exams:dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, "Dashboard Overview")

    def test_non_admin_cannot_login_to_admin_portal(self) -> None:
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "regularuser", "password": "StrongPassword123!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "does not have administrator privileges")

        self.client.force_login(self.regular_user)
        dashboard = self.client.get(reverse("exams:dashboard"))
        self.assertEqual(dashboard.status_code, 403)


class DeploymentBootstrapTests(TestCase):
    def test_health_check_endpoint(self) -> None:
        resp = self.client.get(reverse("health_check"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    @patch.dict(
        os.environ,
        {
            "ADMIN_USERNAME": "deploy_admin",
            "ADMIN_EMAIL": "deploy@example.com",
            "ADMIN_PASSWORD": "StrongDeployPassword123!",
        },
    )
    def test_ensure_admin_command_is_idempotent(self) -> None:
        call_command("ensure_admin")
        user = User.objects.get(username="deploy_admin")
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.can_manage_exams)

        # Second invocation does not fail or duplicate
        call_command("ensure_admin")
        self.assertEqual(User.objects.filter(username="deploy_admin").count(), 1)
