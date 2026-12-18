from decimal import Decimal
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models


class Examination(models.Model):
    """Represents an SQL examination or practice test created by an admin."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        CLOSED = "closed", "Closed"

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    instructions = models.TextField(
        blank=True,
        help_text="Instructions displayed to participants before starting.",
    )
    share_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )
    duration_minutes = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Allowed duration in minutes once a participant starts.",
    )
    total_marks = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    start_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    results_released = models.BooleanField(
        default=False,
        help_text="Allow participants to view the leaderboard before/after closing.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_examinations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self) -> None:
        super().clean()
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError(
                {"end_time": "End date and time must be after start date and time."}
            )

    def __str__(self) -> str:
        return f"{self.title} ({self.get_status_display()})"


class Question(models.Model):
    """An individual SQL question belonging to an examination."""

    class Dialect(models.TextChoices):
        POSTGRESQL = "postgresql", "PostgreSQL"

    examination = models.ForeignKey(
        Examination,
        on_delete=models.CASCADE,
        related_name="questions",
    )
    title = models.CharField(max_length=255)
    description = models.TextField()
    dialect = models.CharField(
        max_length=32,
        choices=Dialect.choices,
        default=Dialect.POSTGRESQL,
    )
    marks = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    display_order = models.PositiveIntegerField(default=1)
    order_matters = models.BooleanField(
        default=False,
        help_text="If checked, row ordering must match expected output.",
    )
    reference_sql = models.TextField(
        help_text="Private reference SQL query visible only to admins.",
    )
    expected_output = models.JSONField(
        default=dict,
        blank=True,
        help_text="Expected columns and rows serialized as JSON.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "id"]
        indexes = [
            models.Index(fields=["examination", "display_order"]),
        ]

    def __str__(self) -> str:
        return f"Q{self.display_order}: {self.title}"


class QuestionDataset(models.Model):
    """Schema DDL and seed DML statements for a question's tables."""

    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name="datasets",
    )
    schema_sql = models.TextField(
        help_text="CREATE TABLE SQL statements for this dataset.",
    )
    seed_sql = models.TextField(
        blank=True,
        help_text="INSERT INTO sample data SQL statements.",
    )
    table_names = models.JSONField(
        default=list,
        blank=True,
        help_text="Extracted table names for participant schema preview.",
    )
    display_order = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "id"]

    def __str__(self) -> str:
        return f"Dataset #{self.display_order} for {self.question.title}"
