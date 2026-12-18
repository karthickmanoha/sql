from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom user model supporting role-based exam admin authorization."""

    is_exam_admin = models.BooleanField(
        default=False,
        help_text="Designates whether this user can access the SQL Arena admin dashboard.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def can_manage_exams(self) -> bool:
        """Return True if user is active and authorized to manage examinations."""
        return bool(
            self.is_active
            and (self.is_superuser or self.is_staff or self.is_exam_admin)
        )

    def __str__(self) -> str:
        return self.get_full_name() or self.username
