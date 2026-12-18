"""Idempotent management command to bootstrap an initial exam admin on free-tier hosts."""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Create an initial superuser/exam admin from ADMIN_USERNAME, ADMIN_EMAIL, "
        "and ADMIN_PASSWORD environment variables if it does not already exist."
    )

    def handle(self, *args, **options) -> None:
        username = os.environ.get("ADMIN_USERNAME", "").strip()
        email = os.environ.get("ADMIN_EMAIL", "").strip()
        password = os.environ.get("ADMIN_PASSWORD", "")

        if not username or not password:
            self.stdout.write(
                "ADMIN_USERNAME or ADMIN_PASSWORD not set; skipping admin bootstrap."
            )
            return

        if User.objects.filter(username=username).exists():
            self.stdout.write(f"Admin user '{username}' already exists; skipping.")
            return

        User.objects.create_superuser(
            username=username,
            email=email,
            password=password,
            is_exam_admin=True,
        )
        self.stdout.write(
            self.style.SUCCESS(f"Created initial exam admin user '{username}'.")
        )
