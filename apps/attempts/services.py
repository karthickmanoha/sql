"""Participant attempt lifecycle, server-side timer, and answer submission services."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.exams.models import Examination, Question
from apps.sql_runner.services import (
    evaluate_participant_submission,
    evaluate_query_result,
    execute_participant_query,
)

from .models import ExamAttempt, ExamResult, Participant, ParticipantAnswer

SESSION_ATTEMPTS_KEY = "sql_arena_attempts"


def get_client_ip(request) -> str | None:
    """Extract client IP address safely."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def ensure_session_key(request) -> str:
    """Ensure the Django session has a persisted key and return it."""
    if not request.session.session_key:
        request.session.save()
    return request.session.session_key


def get_session_attempt_uid(request, examination: Examination) -> str | None:
    """Return the stored attempt_uid for this examination in the current session."""
    mapping = request.session.get(SESSION_ATTEMPTS_KEY, {})
    return mapping.get(str(examination.pk))


def store_session_attempt_uid(request, examination: Examination, attempt: ExamAttempt) -> None:
    """Bind an ExamAttempt UID to the participant's browser session."""
    mapping = request.session.get(SESSION_ATTEMPTS_KEY, {})
    mapping[str(examination.pk)] = str(attempt.attempt_uid)
    request.session[SESSION_ATTEMPTS_KEY] = mapping
    request.session.modified = True


def verify_attempt_session(request, attempt: ExamAttempt) -> bool:
    """Ensure the current browser session owns this attempt."""
    stored_uid = get_session_attempt_uid(request, attempt.examination)
    if stored_uid and stored_uid == str(attempt.attempt_uid):
        return True
    session_key = request.session.session_key
    if session_key and attempt.participant.session_key == session_key:
        store_session_attempt_uid(request, attempt.examination, attempt)
        return True
    return False


def check_exam_availability(examination: Examination) -> tuple[bool, str, str]:
    """
    Validate whether participants may currently enter or start the examination.

    Returns (is_available, message, reason_code).
    """
    now = timezone.now()

    if examination.status == Examination.Status.DRAFT:
        return False, "This examination is not published yet.", "draft"

    if examination.status == Examination.Status.CLOSED:
        return False, "This examination has been closed by the administrator.", "closed"

    if examination.start_time and now < examination.start_time:
        return False, "This examination has not started yet.", "not_started"

    if examination.end_time and now >= examination.end_time:
        return False, "The time window for this examination has ended.", "ended"

    if not examination.questions.exists():
        return False, "This examination does not have any questions yet.", "no_questions"

    return True, "", "available"


def compute_attempt_expiry(*, examination: Examination, started_at) -> object:
    """Compute server-enforced expiry timestamp capped by exam.end_time if set."""
    expires_at = started_at + timedelta(minutes=examination.duration_minutes)
    if examination.end_time and examination.end_time < expires_at:
        expires_at = examination.end_time
    return expires_at


@transaction.atomic
def start_exam_attempt(
    *,
    examination: Examination,
    full_name: str,
    session_key: str,
    ip_address: str | None = None,
) -> ExamAttempt:
    """
    Start a new timed attempt for a participant, preventing duplicate attempts
    by either browser session or participant name for the same examination.
    """
    available, reason, _ = check_exam_availability(examination)
    if not available:
        raise ValidationError(reason)

    cleaned_name = " ".join(full_name.split())
    normalized = cleaned_name.casefold()

    # Check if an attempt already exists in this session
    existing_session_attempt = (
        ExamAttempt.objects.select_for_update()
        .filter(examination=examination, participant__session_key=session_key)
        .first()
    )
    if existing_session_attempt:
        if existing_session_attempt.status == ExamAttempt.Status.IN_PROGRESS:
            return existing_session_attempt
        raise ValidationError(
            "You have already completed this examination from this browser session."
        )

    # Check if another participant with the same name already attempted this exam
    existing_name_attempt = (
        ExamAttempt.objects.select_for_update()
        .filter(examination=examination, participant__normalized_name=normalized)
        .first()
    )
    if existing_name_attempt:
        raise ValidationError(
            "An attempt with this participant name already exists for this examination. "
            "Please use your unique full name."
        )

    participant = Participant.objects.create(
        full_name=cleaned_name,
        session_key=session_key,
    )
    now = timezone.now()
    expires_at = compute_attempt_expiry(examination=examination, started_at=now)
    if expires_at <= now:
        raise ValidationError("The examination time window has already expired.")

    return ExamAttempt.objects.create(
        examination=examination,
        participant=participant,
        status=ExamAttempt.Status.IN_PROGRESS,
        started_at=now,
        expires_at=expires_at,
        ip_address=ip_address,
    )


def get_remaining_seconds(attempt: ExamAttempt) -> int:
    """Return remaining seconds on the server-side clock (0 if expired or finished)."""
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        return 0
    delta = (attempt.expires_at - timezone.now()).total_seconds()
    return max(0, int(delta))


def sync_attempt_expiration(attempt: ExamAttempt) -> ExamAttempt:
    """
    Check server deadline and auto-finalize the attempt if time has expired.
    """
    if attempt.status == ExamAttempt.Status.IN_PROGRESS and timezone.now() >= attempt.expires_at:
        return finalize_attempt(attempt=attempt, timed_out=True)
    return attempt


def run_participant_query(*, attempt: ExamAttempt, question: Question, sql: str):
    """Execute a read-only SQL query for an active attempt without modifying answers."""
    attempt = sync_attempt_expiration(attempt)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        raise ValidationError("Examination time has expired. No further queries can be run.")
    return execute_participant_query(question=question, sql=sql)


@transaction.atomic
def submit_participant_answer(
    *,
    attempt: ExamAttempt,
    question: Question,
    sql: str,
) -> tuple[ParticipantAnswer, object]:
    """
    Execute, automatically evaluate, and save a participant's answer for a question.
    Allows multiple submissions while the attempt is active; latest submission wins.
    """
    if not sql or not sql.strip():
        raise ValidationError("Please write an SQL query before submitting your answer.")

    attempt = ExamAttempt.objects.select_for_update().get(pk=attempt.pk)
    attempt = sync_attempt_expiration(attempt)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        raise ValidationError("Examination deadline has passed. Submissions are closed.")

    exec_result, evaluation = evaluate_participant_submission(
        question=question,
        sql=sql,
    )

    actual_output = (
        {"columns": exec_result.columns, "rows": exec_result.rows}
        if exec_result.success
        else None
    )
    is_correct = bool(evaluation.is_correct) if evaluation else False
    marks_awarded = evaluation.marks_awarded if evaluation else Decimal("0.00")

    answer, _ = ParticipantAnswer.objects.update_or_create(
        attempt=attempt,
        question=question,
        defaults={
            "submitted_sql": sql,
            "actual_output": actual_output,
            "execution_error": exec_result.error if not exec_result.success else "",
            "execution_time_ms": exec_result.execution_time_ms,
            "is_correct": is_correct,
            "marks_awarded": marks_awarded,
        },
    )
    return answer, exec_result


@transaction.atomic
def calculate_and_save_result(*, attempt: ExamAttempt) -> ExamResult:
    """Compute and persist ExamResult totals from all saved ParticipantAnswers."""
    questions = list(attempt.examination.questions.order_by("display_order", "id"))
    answers_by_qid = {
        ans.question_id: ans for ans in attempt.answers.select_related("question")
    }

    total_marks = sum((Decimal(q.marks) for q in questions), Decimal("0.00"))
    if total_marks == Decimal("0.00"):
        total_marks = Decimal(attempt.examination.total_marks)

    marks_obtained = Decimal("0.00")
    correct_count = 0
    for q in questions:
        ans = answers_by_qid.get(q.pk)
        if ans is not None:
            marks_obtained += Decimal(ans.marks_awarded)
            if ans.is_correct:
                correct_count += 1

    incorrect_count = max(0, len(questions) - correct_count)
    if total_marks > Decimal("0.00"):
        percentage = ((marks_obtained / total_marks) * Decimal("100")).quantize(
            Decimal("0.01")
        )
    else:
        percentage = Decimal("0.00")

    completed_at = attempt.completed_at or timezone.now()
    completion_seconds = max(
        0,
        int((completed_at - attempt.started_at).total_seconds()),
    )

    result, _ = ExamResult.objects.update_or_create(
        attempt=attempt,
        defaults={
            "examination": attempt.examination,
            "participant": attempt.participant,
            "total_marks": total_marks.quantize(Decimal("0.01")),
            "marks_obtained": marks_obtained.quantize(Decimal("0.01")),
            "percentage": percentage,
            "correct_count": correct_count,
            "incorrect_count": incorrect_count,
            "completion_seconds": completion_seconds,
        },
    )
    return result


@transaction.atomic
def re_evaluate_attempt_answers(*, attempt: ExamAttempt, strategy=None) -> ExamResult:
    """
    Re-evaluate already-saved ParticipantAnswer outputs against updated question
    expected_output/marks/order_matters settings without re-running SQL.
    """
    answers = list(attempt.answers.select_related("question"))
    for ans in answers:
        if ans.actual_output and not ans.execution_error:
            evaluation = evaluate_query_result(
                actual_columns=ans.actual_output.get("columns", []),
                actual_rows=ans.actual_output.get("rows", []),
                expected_output=ans.question.expected_output,
                max_marks=Decimal(ans.question.marks),
                order_matters=ans.question.order_matters,
                strategy=strategy,
            )
            ans.is_correct = evaluation.is_correct
            ans.marks_awarded = evaluation.marks_awarded
        else:
            ans.is_correct = False
            ans.marks_awarded = Decimal("0.00")
        ans.save(update_fields=["is_correct", "marks_awarded"])

    return calculate_and_save_result(attempt=attempt)


@transaction.atomic
def finalize_attempt(*, attempt: ExamAttempt, timed_out: bool = False) -> ExamAttempt:
    """
    Mark an attempt as completed (SUBMITTED or TIMED_OUT) and persist ExamResult.
    Idempotent if already finalized.
    """
    attempt = ExamAttempt.objects.select_for_update().select_related(
        "examination", "participant"
    ).get(pk=attempt.pk)

    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        if not hasattr(attempt, "result"):
            calculate_and_save_result(attempt=attempt)
        return attempt

    now = timezone.now()
    if timed_out or now >= attempt.expires_at:
        attempt.status = ExamAttempt.Status.TIMED_OUT
        attempt.completed_at = min(now, attempt.expires_at)
    else:
        attempt.status = ExamAttempt.Status.SUBMITTED
        attempt.completed_at = now

    attempt.save(update_fields=["status", "completed_at"])
    calculate_and_save_result(attempt=attempt)
    return attempt
