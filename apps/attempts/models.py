from decimal import Decimal
import uuid

from django.db import models
from django.utils import timezone

from apps.exams.models import Examination, Question


class Participant(models.Model):
    """Represents an unauthenticated exam participant identified by name and session."""

    full_name = models.CharField(max_length=150)
    normalized_name = models.CharField(max_length=150, db_index=True)
    session_key = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs) -> None:
        self.full_name = " ".join(self.full_name.split())
        self.normalized_name = self.full_name.casefold()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.full_name


class ExamAttempt(models.Model):
    """Tracks a single participant's timed attempt on an examination."""

    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In Progress"
        SUBMITTED = "submitted", "Submitted"
        TIMED_OUT = "timed_out", "Timed Out"

    attempt_uid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )
    examination = models.ForeignKey(
        Examination,
        on_delete=models.CASCADE,
        related_name="attempts",
    )
    participant = models.ForeignKey(
        Participant,
        on_delete=models.CASCADE,
        related_name="attempts",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
        db_index=True,
    )
    started_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["examination", "participant"],
                name="uniq_attempt_per_exam_participant",
            ),
        ]

    @property
    def is_expired(self) -> bool:
        """Return True if the server-enforced deadline has passed."""
        return timezone.now() >= self.expires_at

    def __str__(self) -> str:
        return f"{self.participant.full_name} - {self.examination.title} ({self.status})"


class ParticipantAnswer(models.Model):
    """Stores a participant's submitted SQL query and automatic evaluation result."""

    attempt = models.ForeignKey(
        ExamAttempt,
        on_delete=models.CASCADE,
        related_name="answers",
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name="participant_answers",
    )
    submitted_sql = models.TextField(blank=True)
    actual_output = models.JSONField(null=True, blank=True)
    execution_error = models.TextField(blank=True)
    execution_time_ms = models.PositiveIntegerField(null=True, blank=True)
    is_correct = models.BooleanField(default=False)
    marks_awarded = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    submitted_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["question__display_order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["attempt", "question"],
                name="uniq_answer_per_attempt_question",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.attempt.participant.full_name} - {self.question.title}"


class ExamResult(models.Model):
    """Aggregated final examination score and completion metrics for leaderboard ranking."""

    attempt = models.OneToOneField(
        ExamAttempt,
        on_delete=models.CASCADE,
        related_name="result",
    )
    examination = models.ForeignKey(
        Examination,
        on_delete=models.CASCADE,
        related_name="results",
    )
    participant = models.ForeignKey(
        Participant,
        on_delete=models.CASCADE,
        related_name="results",
    )
    total_marks = models.DecimalField(max_digits=7, decimal_places=2)
    marks_obtained = models.DecimalField(max_digits=7, decimal_places=2)
    percentage = models.DecimalField(max_digits=5, decimal_places=2)
    correct_count = models.PositiveIntegerField(default=0)
    incorrect_count = models.PositiveIntegerField(default=0)
    completion_seconds = models.PositiveIntegerField(default=0)
    calculated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-marks_obtained", "completion_seconds", "calculated_at"]

    def __str__(self) -> str:
        return (
            f"{self.participant.full_name}: "
            f"{self.marks_obtained}/{self.total_marks} ({self.percentage}%)"
        )
