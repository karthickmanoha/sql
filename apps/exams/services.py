"""Business logic and dashboard aggregation services for examinations."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Max, Q, Sum

from apps.attempts.models import ExamAttempt, ExamResult, Participant
from apps.exams.models import Examination, Question
from apps.exams.utils import extract_table_names


def get_dashboard_metrics() -> dict:
    """Compute summary metrics for the admin dashboard."""
    exam_stats = Examination.objects.aggregate(
        total_examinations=Count("id"),
        published_examinations=Count(
            "id", filter=Q(status=Examination.Status.PUBLISHED)
        ),
    )

    total_participants = Participant.objects.count()
    completed_examinations = ExamAttempt.objects.filter(
        status__in=[ExamAttempt.Status.SUBMITTED, ExamAttempt.Status.TIMED_OUT]
    ).count()

    avg_result = ExamResult.objects.aggregate(avg_marks=Avg("marks_obtained"))
    average_marks = avg_result["avg_marks"]
    if average_marks is None:
        average_marks = Decimal("0.00")
    else:
        average_marks = Decimal(average_marks).quantize(Decimal("0.01"))

    return {
        "total_examinations": exam_stats["total_examinations"] or 0,
        "published_examinations": exam_stats["published_examinations"] or 0,
        "total_participants": total_participants,
        "completed_examinations": completed_examinations,
        "average_marks": average_marks,
    }


@transaction.atomic
def create_examination(*, form_data: dict, created_by) -> Examination:
    """Persist a new Examination created by an authorized admin."""
    exam = Examination(created_by=created_by, **form_data)
    exam.full_clean()
    exam.save()
    return exam


@transaction.atomic
def update_examination(*, examination: Examination, form_data: dict) -> Examination:
    """Update an existing Examination's fields and validate invariants."""
    for field, value in form_data.items():
        setattr(examination, field, value)
    examination.full_clean()
    examination.save()
    return examination


@transaction.atomic
def set_examination_publish_state(
    *, examination: Examination, publish: bool
) -> Examination:
    """Publish or unpublish an examination cleanly."""
    if publish:
        examination.status = Examination.Status.PUBLISHED
    else:
        if examination.status == Examination.Status.PUBLISHED:
            examination.status = Examination.Status.DRAFT
    examination.save(update_fields=["status", "updated_at"])
    return examination


@transaction.atomic
def close_examination(*, examination: Examination) -> Examination:
    """Close an examination, finalizing any expired attempts and preventing new entries."""
    examination.status = Examination.Status.CLOSED
    examination.save(update_fields=["status", "updated_at"])
    return examination


@transaction.atomic
def toggle_examination_publish(examination: Examination) -> tuple[Examination, bool]:
    """Toggle examination between published and draft. Returns (exam, is_now_published)."""
    if examination.status == Examination.Status.PUBLISHED:
        set_examination_publish_state(examination=examination, publish=False)
        return examination, False
    set_examination_publish_state(examination=examination, publish=True)
    return examination, True


def can_publish_examination(examination: Examination) -> tuple[bool, str]:
    """
    Validate whether an examination is ready for publishing.

    Note: In Phase 2 (before Phase 3 question creation), admins may create and
    publish exam shells or keep them as drafts; once questions exist, this helper
    can enforce stricter rules if desired.
    """
    if examination.start_time and examination.end_time:
        if examination.end_time <= examination.start_time:
            return False, "End time must be after start time."
    return True, ""


def delete_examination(examination: Examination) -> str:
    """Delete an examination and return its title for confirmation messaging."""
    title = examination.title
    if examination.attempts.exists():
        raise ValidationError(
            "Cannot delete an examination that already has participant attempts. "
            "Close or unpublish it instead."
        )
    examination.delete()
    return title


def get_next_question_order(examination: Examination) -> int:
    """Return the next sequential display_order for a new question in an exam."""
    max_order = examination.questions.aggregate(max_order=Max("display_order"))[
        "max_order"
    ]
    return (max_order or 0) + 1


def get_exam_question_marks_sum(examination: Examination) -> Decimal:
    """Return the sum of marks across all questions in an examination."""
    total = examination.questions.aggregate(total=Sum("marks"))["total"]
    return Decimal(total or "0.00").quantize(Decimal("0.01"))


@transaction.atomic
def save_question_and_datasets(
    *,
    examination: Examination,
    question_form,
    dataset_formset,
) -> Question:
    """Persist a Question and its QuestionDataset formset, updating table_names."""
    question = question_form.save(commit=False)
    question.examination = examination
    question.expected_output = question_form.cleaned_data.get("expected_output_json", {})
    question.full_clean()
    question.save()

    datasets = dataset_formset.save(commit=False)
    for deleted_obj in dataset_formset.deleted_objects:
        deleted_obj.delete()

    for idx, dataset in enumerate(datasets, start=1):
        dataset.question = question
        if not dataset.display_order:
            dataset.display_order = idx
        dataset.table_names = extract_table_names(dataset.schema_sql)
        dataset.save()

    return question


@transaction.atomic
def delete_question(question: Question) -> tuple[Examination, str]:
    """Delete a question and re-sequence remaining questions' display_order."""
    examination = question.examination
    title = question.title
    if examination.attempts.exists():
        raise ValidationError(
            "Cannot delete questions from an examination that already has participant attempts."
        )
    question.delete()
    normalize_question_orders(examination)
    return examination, title


@transaction.atomic
def normalize_question_orders(examination: Examination) -> None:
    """Re-number display_order sequentially from 1..N."""
    questions = list(examination.questions.order_by("display_order", "id"))
    for idx, question in enumerate(questions, start=1):
        if question.display_order != idx:
            question.display_order = idx
            question.save(update_fields=["display_order", "updated_at"])


@transaction.atomic
def move_question_order(*, question: Question, direction: str) -> bool:
    """Move a question up or down relative to sibling questions."""
    if direction not in {"up", "down"}:
        return False

    questions = list(question.examination.questions.order_by("display_order", "id"))
    index = next((i for i, q in enumerate(questions) if q.pk == question.pk), None)
    if index is None:
        return False

    target_index = index - 1 if direction == "up" else index + 1
    if target_index < 0 or target_index >= len(questions):
        return False

    questions[index], questions[target_index] = questions[target_index], questions[index]
    for idx, q in enumerate(questions, start=1):
        if q.display_order != idx:
            q.display_order = idx
            q.save(update_fields=["display_order", "updated_at"])
    return True


@transaction.atomic
def reorder_questions(*, examination: Examination, ordered_ids: list[int]) -> None:
    """Reorder all questions in an examination according to ordered_ids."""
    questions = {q.pk: q for q in examination.questions.all()}
    if len(ordered_ids) != len(questions) or set(ordered_ids) != set(questions.keys()):
        raise ValidationError("Invalid question order payload.")

    for idx, q_id in enumerate(ordered_ids, start=1):
        q = questions[q_id]
        if q.display_order != idx:
            q.display_order = idx
            q.save(update_fields=["display_order", "updated_at"])

