import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.accounts.services import is_exam_admin
from apps.exams.models import Examination, Question

from .forms import ParticipantStartForm
from .models import ExamAttempt
from .reporting import (
    get_exam_ranked_results,
    is_leaderboard_visible_to_participant,
)
from .services import (
    calculate_and_save_result,
    check_exam_availability,
    ensure_session_key,
    finalize_attempt,
    get_client_ip,
    get_remaining_seconds,
    get_session_attempt_uid,
    run_participant_query,
    start_exam_attempt,
    store_session_attempt_uid,
    submit_participant_answer,
    sync_attempt_expiration,
    verify_attempt_session,
)
from .utils import format_duration_seconds


def _get_authorized_attempt_or_403(request, attempt_uid) -> ExamAttempt:
    attempt = get_object_or_404(
        ExamAttempt.objects.select_related("examination", "participant"),
        attempt_uid=attempt_uid,
    )
    if not verify_attempt_session(request, attempt):
        raise PermissionDenied("You do not have access to this examination attempt.")
    return attempt


class ExamEntryView(View):
    """Landing/registration screen for participants opening a published exam link."""

    template_name = "attempts/exam_entry.html"
    unavailable_template_name = "attempts/exam_unavailable.html"

    def get(self, request, share_token):
        exam = get_object_or_404(Examination, share_token=share_token)

        # Resume or show result if this browser session already has an attempt
        existing_uid = get_session_attempt_uid(request, exam)
        if existing_uid:
            existing = ExamAttempt.objects.filter(
                attempt_uid=existing_uid, examination=exam
            ).first()
            if existing:
                existing = sync_attempt_expiration(existing)
                if existing.status == ExamAttempt.Status.IN_PROGRESS:
                    return redirect("attempts:workspace", attempt_uid=existing.attempt_uid)
                return redirect("attempts:result", attempt_uid=existing.attempt_uid)

        available, reason, reason_code = check_exam_availability(exam)
        if not available:
            return render(
                request,
                self.unavailable_template_name,
                {
                    "exam": exam,
                    "reason": reason,
                    "reason_code": reason_code,
                    "leaderboard_visible": is_leaderboard_visible_to_participant(exam),
                },
            )

        form = ParticipantStartForm()
        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "question_count": exam.questions.count(),
                "form": form,
            },
        )

    def post(self, request, share_token):
        exam = get_object_or_404(Examination, share_token=share_token)
        available, reason, reason_code = check_exam_availability(exam)
        if not available:
            return render(
                request,
                self.unavailable_template_name,
                {
                    "exam": exam,
                    "reason": reason,
                    "reason_code": reason_code,
                    "leaderboard_visible": is_leaderboard_visible_to_participant(exam),
                },
            )

        form = ParticipantStartForm(request.POST)
        if form.is_valid():
            session_key = ensure_session_key(request)
            try:
                attempt = start_exam_attempt(
                    examination=exam,
                    full_name=form.cleaned_data["full_name"],
                    session_key=session_key,
                    ip_address=get_client_ip(request),
                )
            except ValidationError as exc:
                form.add_error("full_name", exc.message)
            else:
                store_session_attempt_uid(request, exam, attempt)
                return redirect("attempts:workspace", attempt_uid=attempt.attempt_uid)

        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "question_count": exam.questions.count(),
                "form": form,
            },
        )


class ExamWorkspaceView(View):
    """Main distraction-free SQL examination interface with timer and CodeMirror editor."""

    template_name = "attempts/exam_workspace.html"

    def get(self, request, attempt_uid):
        attempt = _get_authorized_attempt_or_403(request, attempt_uid)
        attempt = sync_attempt_expiration(attempt)

        if attempt.status != ExamAttempt.Status.IN_PROGRESS:
            return redirect("attempts:result", attempt_uid=attempt.attempt_uid)

        exam = attempt.examination
        questions = list(
            exam.questions.prefetch_related("datasets").order_by("display_order", "id")
        )
        if not questions:
            messages.error(request, "This examination has no questions.")
            return redirect("accounts:home")

        # Determine active question via ?q=<id> or default to first
        requested_qid = request.GET.get("q")
        current_index = 0
        if requested_qid:
            for idx, q in enumerate(questions):
                if str(q.pk) == str(requested_qid):
                    current_index = idx
                    break

        current_question = questions[current_index]
        prev_question = questions[current_index - 1] if current_index > 0 else None
        next_question = (
            questions[current_index + 1] if current_index + 1 < len(questions) else None
        )

        answers_by_qid = {
            ans.question_id: ans for ans in attempt.answers.all()
        }
        current_answer = answers_by_qid.get(current_question.pk)

        question_nav = [
            {
                "question": q,
                "number": idx + 1,
                "is_current": q.pk == current_question.pk,
                "is_answered": q.pk in answers_by_qid,
            }
            for idx, q in enumerate(questions)
        ]

        return render(
            request,
            self.template_name,
            {
                "attempt": attempt,
                "exam": exam,
                "participant": attempt.participant,
                "current_question": current_question,
                "current_number": current_index + 1,
                "total_questions": len(questions),
                "prev_question": prev_question,
                "next_question": next_question,
                "question_nav": question_nav,
                "datasets": current_question.datasets.order_by("display_order", "id"),
                "saved_sql": current_answer.submitted_sql if current_answer else "",
                "has_submitted_answer": current_answer is not None,
                "remaining_seconds": get_remaining_seconds(attempt),
            },
        )


class ExecuteQueryAPIView(View):
    """AJAX endpoint executing a participant's SQL query in the isolated sandbox."""

    def post(self, request, attempt_uid, question_id: int):
        attempt = _get_authorized_attempt_or_403(request, attempt_uid)
        question = get_object_or_404(
            Question.objects.prefetch_related("datasets"),
            pk=question_id,
            examination=attempt.examination,
        )

        attempt = sync_attempt_expiration(attempt)
        if attempt.status != ExamAttempt.Status.IN_PROGRESS:
            return JsonResponse(
                {
                    "success": False,
                    "expired": True,
                    "error": "Examination time has expired.",
                    "redirect_url": reverse(
                        "attempts:result", kwargs={"attempt_uid": attempt.attempt_uid}
                    ),
                },
                status=403,
            )

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse(
                {"success": False, "error": "Invalid JSON request."}, status=400
            )

        sql = payload.get("sql", "")
        try:
            result = run_participant_query(attempt=attempt, question=question, sql=sql)
        except ValidationError as exc:
            return JsonResponse(
                {
                    "success": False,
                    "expired": True,
                    "error": exc.message,
                    "redirect_url": reverse(
                        "attempts:result", kwargs={"attempt_uid": attempt.attempt_uid}
                    ),
                },
                status=403,
            )

        status_code = 200 if result.success else 400
        return JsonResponse(
            {
                "success": result.success,
                "columns": result.columns,
                "rows": result.rows,
                "row_count": result.row_count,
                "truncated": result.truncated,
                "execution_time_ms": result.execution_time_ms,
                "error": result.error,
                "remaining_seconds": get_remaining_seconds(attempt),
            },
            status=status_code,
        )


class SubmitAnswerAPIView(View):
    """AJAX endpoint executing, evaluating, and saving a participant's answer."""

    def post(self, request, attempt_uid, question_id: int):
        attempt = _get_authorized_attempt_or_403(request, attempt_uid)
        question = get_object_or_404(
            Question.objects.prefetch_related("datasets"),
            pk=question_id,
            examination=attempt.examination,
        )

        attempt = sync_attempt_expiration(attempt)
        if attempt.status != ExamAttempt.Status.IN_PROGRESS:
            return JsonResponse(
                {
                    "success": False,
                    "expired": True,
                    "error": "Examination deadline has passed.",
                    "redirect_url": reverse(
                        "attempts:result", kwargs={"attempt_uid": attempt.attempt_uid}
                    ),
                },
                status=403,
            )

        try:
            payload = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse(
                {"success": False, "error": "Invalid JSON request."}, status=400
            )

        sql = payload.get("sql", "")
        if not sql or not sql.strip():
            return JsonResponse(
                {
                    "success": False,
                    "saved": False,
                    "error": "Please write an SQL query before submitting your answer.",
                    "remaining_seconds": get_remaining_seconds(attempt),
                },
                status=400,
            )

        try:
            _, exec_result = submit_participant_answer(
                attempt=attempt, question=question, sql=sql
            )
        except ValidationError as exc:
            return JsonResponse(
                {
                    "success": False,
                    "expired": True,
                    "error": exc.message,
                    "redirect_url": reverse(
                        "attempts:result", kwargs={"attempt_uid": attempt.attempt_uid}
                    ),
                },
                status=403,
            )

        # Intentionally do NOT expose expected_output or marks during active exam
        return JsonResponse(
            {
                "success": exec_result.success,
                "saved": True,
                "columns": exec_result.columns,
                "rows": exec_result.rows,
                "row_count": exec_result.row_count,
                "truncated": exec_result.truncated,
                "execution_time_ms": exec_result.execution_time_ms,
                "error": exec_result.error,
                "remaining_seconds": get_remaining_seconds(attempt),
            },
            status=200,
        )


class FinishExamView(View):
    """Finalize an active examination attempt (manual submit or timer expiry)."""

    def post(self, request, attempt_uid):
        attempt = _get_authorized_attempt_or_403(request, attempt_uid)
        auto_submit = request.POST.get("auto_submit") == "1"
        attempt = finalize_attempt(attempt=attempt, timed_out=auto_submit)

        result_url = reverse(
            "attempts:result", kwargs={"attempt_uid": attempt.attempt_uid}
        )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": True, "redirect_url": result_url})
        return redirect(result_url)


class AttemptResultView(View):
    """Display the participant's final examination summary after completion."""

    template_name = "attempts/attempt_result.html"

    def get(self, request, attempt_uid):
        attempt = _get_authorized_attempt_or_403(request, attempt_uid)
        attempt = sync_attempt_expiration(attempt)

        if attempt.status == ExamAttempt.Status.IN_PROGRESS:
            return redirect("attempts:workspace", attempt_uid=attempt.attempt_uid)

        result = getattr(attempt, "result", None)
        if result is None:
            result = calculate_and_save_result(attempt=attempt)

        questions = list(
            attempt.examination.questions.order_by("display_order", "id")
        )
        answers_by_qid = {
            ans.question_id: ans for ans in attempt.answers.select_related("question")
        }
        question_breakdown = []
        unanswered_count = 0
        for idx, question in enumerate(questions, start=1):
            ans = answers_by_qid.get(question.pk)
            if ans is None:
                unanswered_count += 1
            question_breakdown.append(
                {
                    "number": idx,
                    "question": question,
                    "answer": ans,
                }
            )

        leaderboard_visible = is_leaderboard_visible_to_participant(attempt.examination)
        participant_rank = None
        if leaderboard_visible:
            ranked_rows = get_exam_ranked_results(attempt.examination)
            for row in ranked_rows:
                if row["attempt"].pk == attempt.pk:
                    participant_rank = row["rank"]
                    break

        return render(
            request,
            self.template_name,
            {
                "attempt": attempt,
                "exam": attempt.examination,
                "participant": attempt.participant,
                "result": result,
                "completion_duration": format_duration_seconds(result.completion_seconds),
                "question_breakdown": question_breakdown,
                "unanswered_count": unanswered_count,
                "leaderboard_visible": leaderboard_visible,
                "participant_rank": participant_rank,
            },
        )


class ExamLeaderboardView(View):
    """Public/participant leaderboard shown after exam closes or admin releases results."""

    template_name = "attempts/leaderboard.html"

    def get(self, request, share_token):
        exam = get_object_or_404(Examination, share_token=share_token)
        can_view = is_exam_admin(request.user) or is_leaderboard_visible_to_participant(exam)

        if not can_view:
            return render(
                request,
                self.template_name,
                {
                    "exam": exam,
                    "can_view": False,
                    "ranked_rows": [],
                    "current_attempt_uid": get_session_attempt_uid(request, exam),
                },
            )

        ranked_rows = get_exam_ranked_results(exam)
        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "can_view": True,
                "ranked_rows": ranked_rows,
                "current_attempt_uid": get_session_attempt_uid(request, exam),
            },
        )
