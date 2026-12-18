import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    ListView,
    TemplateView,
    UpdateView,
)

from apps.accounts.mixins import AdminRequiredMixin
from apps.attempts.models import ExamAttempt
from apps.attempts.reporting import (
    build_results_csv_response,
    build_results_excel_response,
    get_exam_ranked_results,
    get_exam_report_summary,
)
from apps.attempts.services import sync_attempt_expiration
from apps.attempts.utils import format_duration_seconds
from apps.sql_runner.services import execute_admin_preview_query

from .forms import ExaminationForm, QuestionDatasetFormSet, QuestionForm
from .models import Examination, Question
from .services import (
    can_publish_examination,
    close_examination,
    create_examination,
    delete_examination,
    delete_question,
    get_dashboard_metrics,
    get_exam_question_marks_sum,
    get_next_question_order,
    move_question_order,
    reorder_questions,
    save_question_and_datasets,
    toggle_examination_publish,
    update_examination,
)
from .utils import format_json_pretty, validate_expected_output_payload


class AdminDashboardView(AdminRequiredMixin, TemplateView):
    """Main admin dashboard showing platform metrics and recent examinations."""

    template_name = "exams/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["metrics"] = get_dashboard_metrics()
        context["recent_examinations"] = (
            Examination.objects.select_related("created_by")
            .annotate(
                question_count=Count("questions", distinct=True),
                attempt_count=Count("attempts", distinct=True),
            )
            .order_by("-created_at")[:6]
        )
        context["active_nav"] = "dashboard"
        return context


class ExaminationListView(AdminRequiredMixin, ListView):
    """Searchable and filterable list of all examinations."""

    model = Examination
    template_name = "exams/exam_list.html"
    context_object_name = "examinations"
    paginate_by = 12

    def get_queryset(self):
        queryset = (
            Examination.objects.select_related("created_by")
            .annotate(
                question_count=Count("questions", distinct=True),
                attempt_count=Count("attempts", distinct=True),
            )
            .order_by("-created_at")
        )
        query = self.request.GET.get("q", "").strip()
        status_filter = self.request.GET.get("status", "").strip()

        if query:
            queryset = queryset.filter(
                Q(title__icontains=query) | Q(description__icontains=query)
            )
        if status_filter in Examination.Status.values:
            queryset = queryset.filter(status=status_filter)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["search_query"] = self.request.GET.get("q", "").strip()
        context["status_filter"] = self.request.GET.get("status", "").strip()
        context["status_choices"] = Examination.Status.choices
        context["active_nav"] = "exams"
        return context


class ExaminationCreateView(AdminRequiredMixin, CreateView):
    """Create a new SQL examination."""

    model = Examination
    form_class = ExaminationForm
    template_name = "exams/exam_form.html"

    def form_valid(self, form):
        self.object = create_examination(
            form_data=form.cleaned_data,
            created_by=self.request.user,
        )
        messages.success(
            self.request,
            f'Examination "{self.object.title}" was created successfully.',
        )
        return redirect("exams:exam_detail", pk=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_edit"] = False
        context["active_nav"] = "exams"
        return context


class ExaminationDetailView(AdminRequiredMixin, DetailView):
    """Display full examination metadata, share link, and questions overview."""

    model = Examination
    template_name = "exams/exam_detail.html"
    context_object_name = "exam"

    def get_queryset(self):
        return Examination.objects.select_related("created_by").prefetch_related(
            "questions__datasets"
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        exam = self.object
        questions = list(exam.questions.order_by("display_order", "id"))
        context["questions"] = questions
        context["question_marks_sum"] = get_exam_question_marks_sum(exam)
        context["missing_expected_count"] = sum(
            1 for q in questions if not q.expected_output or not q.expected_output.get("columns")
        )
        context["attempt_count"] = exam.attempts.count()
        context["share_url"] = self.request.build_absolute_uri(
            reverse("attempts:exam_entry", kwargs={"share_token": exam.share_token})
        )
        context["active_nav"] = "exams"
        return context


class ExaminationUpdateView(AdminRequiredMixin, UpdateView):
    """Edit an existing SQL examination."""

    model = Examination
    form_class = ExaminationForm
    template_name = "exams/exam_form.html"
    context_object_name = "exam"

    def form_valid(self, form):
        self.object = update_examination(
            examination=self.object,
            form_data=form.cleaned_data,
        )
        messages.success(
            self.request,
            f'Examination "{self.object.title}" was updated successfully.',
        )
        return redirect("exams:exam_detail", pk=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["is_edit"] = True
        context["active_nav"] = "exams"
        return context


class ExaminationDeleteView(AdminRequiredMixin, DeleteView):
    """Confirm and delete an examination."""

    model = Examination
    template_name = "exams/exam_confirm_delete.html"
    context_object_name = "exam"
    success_url = reverse_lazy("exams:exam_list")

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        try:
            title = delete_examination(self.object)
            messages.success(request, f'Examination "{title}" was deleted.')
            return redirect(self.success_url)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect("exams:exam_detail", pk=self.object.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["active_nav"] = "exams"
        return context


class ExaminationTogglePublishView(AdminRequiredMixin, View):
    """Publish or unpublish an examination via CSRF-protected POST."""

    def post(self, request, pk: int):
        exam = get_object_or_404(Examination, pk=pk)
        if exam.status != Examination.Status.PUBLISHED:
            allowed, reason = can_publish_examination(exam)
            if not allowed:
                messages.error(request, reason)
                return redirect("exams:exam_detail", pk=exam.pk)

        _, is_published = toggle_examination_publish(exam)
        if is_published:
            messages.success(
                request,
                f'Examination "{exam.title}" is now published.',
            )
        else:
            messages.info(
                request,
                f'Examination "{exam.title}" has been unpublished (set to Draft).',
            )

        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}
        ):
            return redirect(next_url)
        return redirect(reverse("exams:exam_detail", kwargs={"pk": exam.pk}))


class QuestionCreateView(AdminRequiredMixin, View):
    """Create a new SQL question and its multi-table datasets for an examination."""

    template_name = "exams/question_form.html"

    def get(self, request, exam_pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question_form = QuestionForm(
            initial={"display_order": get_next_question_order(exam)}
        )
        dataset_formset = QuestionDatasetFormSet(prefix="datasets")
        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "form": question_form,
                "dataset_formset": dataset_formset,
                "is_edit": False,
                "active_nav": "exams",
            },
        )

    def post(self, request, exam_pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question_form = QuestionForm(request.POST)
        dataset_formset = QuestionDatasetFormSet(request.POST, prefix="datasets")

        if question_form.is_valid() and dataset_formset.is_valid():
            question = save_question_and_datasets(
                examination=exam,
                question_form=question_form,
                dataset_formset=dataset_formset,
            )
            messages.success(
                request,
                f'Question "{question.title}" was added. Preview and test it before publishing.',
            )
            if request.POST.get("save_action") == "save_and_preview":
                return redirect(
                    "exams:question_preview", exam_pk=exam.pk, pk=question.pk
                )
            return redirect("exams:exam_detail", pk=exam.pk)

        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "form": question_form,
                "dataset_formset": dataset_formset,
                "is_edit": False,
                "active_nav": "exams",
            },
        )


class QuestionUpdateView(AdminRequiredMixin, View):
    """Edit an existing SQL question and its datasets."""

    template_name = "exams/question_form.html"

    def get(self, request, exam_pk: int, pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question = get_object_or_404(Question, pk=pk, examination=exam)
        question_form = QuestionForm(instance=question)
        dataset_formset = QuestionDatasetFormSet(instance=question, prefix="datasets")
        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "question": question,
                "form": question_form,
                "dataset_formset": dataset_formset,
                "is_edit": True,
                "active_nav": "exams",
            },
        )

    def post(self, request, exam_pk: int, pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question = get_object_or_404(Question, pk=pk, examination=exam)
        question_form = QuestionForm(request.POST, instance=question)
        dataset_formset = QuestionDatasetFormSet(
            request.POST, instance=question, prefix="datasets"
        )

        if question_form.is_valid() and dataset_formset.is_valid():
            question = save_question_and_datasets(
                examination=exam,
                question_form=question_form,
                dataset_formset=dataset_formset,
            )
            messages.success(request, f'Question "{question.title}" was updated.')
            if request.POST.get("save_action") == "save_and_preview":
                return redirect(
                    "exams:question_preview", exam_pk=exam.pk, pk=question.pk
                )
            return redirect("exams:exam_detail", pk=exam.pk)

        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "question": question,
                "form": question_form,
                "dataset_formset": dataset_formset,
                "is_edit": True,
                "active_nav": "exams",
            },
        )


class QuestionDeleteView(AdminRequiredMixin, DeleteView):
    """Confirm and delete a question from an examination."""

    model = Question
    template_name = "exams/question_confirm_delete.html"
    context_object_name = "question"

    def get_object(self, queryset=None):
        exam = get_object_or_404(Examination, pk=self.kwargs["exam_pk"])
        return get_object_or_404(Question, pk=self.kwargs["pk"], examination=exam)

    def post(self, request, *args, **kwargs):
        question = self.get_object()
        try:
            exam, title = delete_question(question)
            messages.success(request, f'Question "{title}" was deleted.')
            return redirect("exams:exam_detail", pk=exam.pk)
        except ValidationError as exc:
            messages.error(request, exc.message)
            return redirect("exams:exam_detail", pk=question.examination.pk)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["exam"] = self.object.examination
        context["active_nav"] = "exams"
        return context


class QuestionMoveView(AdminRequiredMixin, View):
    """Move a question up or down in display order via POST."""

    def post(self, request, exam_pk: int, pk: int, direction: str):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question = get_object_or_404(Question, pk=pk, examination=exam)
        move_question_order(question=question, direction=direction)
        return redirect("exams:exam_detail", pk=exam.pk)


class QuestionReorderView(AdminRequiredMixin, View):
    """AJAX endpoint to persist reordered question IDs."""

    def post(self, request, exam_pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        try:
            payload = json.loads(request.body.decode("utf-8"))
            ordered_ids = [int(qid) for qid in payload.get("ordered_ids", [])]
            reorder_questions(examination=exam, ordered_ids=ordered_ids)
        except (ValueError, TypeError, ValidationError, json.JSONDecodeError) as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        return JsonResponse({"ok": True})


class QuestionPreviewView(AdminRequiredMixin, DetailView):
    """Admin question preview and interactive SQL test console."""

    model = Question
    template_name = "exams/question_preview.html"
    context_object_name = "question"

    def get_object(self, queryset=None):
        exam = get_object_or_404(Examination, pk=self.kwargs["exam_pk"])
        return get_object_or_404(
            Question.objects.select_related("examination").prefetch_related("datasets"),
            pk=self.kwargs["pk"],
            examination=exam,
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        question = self.object
        context["exam"] = question.examination
        context["datasets"] = question.datasets.order_by("display_order", "id")
        context["expected_output_pretty"] = format_json_pretty(question.expected_output)
        context["active_nav"] = "exams"
        return context


class QuestionTestQueryView(AdminRequiredMixin, View):
    """AJAX endpoint allowing admin to test SQL against question datasets."""

    def post(self, request, exam_pk: int, pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question = get_object_or_404(
            Question.objects.prefetch_related("datasets"),
            pk=pk,
            examination=exam,
        )
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse(
                {"success": False, "error": "Invalid JSON request."}, status=400
            )

        sql = (payload.get("sql") or "").strip()
        datasets = list(question.datasets.order_by("display_order", "id"))
        if not datasets:
            return JsonResponse(
                {
                    "success": False,
                    "error": "This question has no table creation datasets yet.",
                },
                status=400,
            )

        result = execute_admin_preview_query(datasets=datasets, sql=sql)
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
                "sandbox_configured": result.sandbox_configured,
            },
            status=status_code,
        )


class QuestionSaveExpectedOutputView(AdminRequiredMixin, View):
    """AJAX endpoint to persist verified test output as question's expected_output."""

    def post(self, request, exam_pk: int, pk: int):
        exam = get_object_or_404(Examination, pk=exam_pk)
        question = get_object_or_404(Question, pk=pk, examination=exam)
        try:
            payload = json.loads(request.body.decode("utf-8"))
            normalized = validate_expected_output_payload(
                {
                    "columns": payload.get("columns", []),
                    "rows": payload.get("rows", []),
                }
            )
        except (ValueError, json.JSONDecodeError) as exc:
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)

        question.expected_output = normalized
        question.save(update_fields=["expected_output", "updated_at"])
        return JsonResponse(
            {
                "ok": True,
                "expected_output": normalized,
                "row_count": len(normalized.get("rows", [])),
            }
        )


class AdminExamResultsView(AdminRequiredMixin, DetailView):
    """Admin view displaying all participant results, rankings, and export options."""

    model = Examination
    template_name = "exams/exam_results.html"
    context_object_name = "exam"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        exam = self.object
        ranked_rows = get_exam_ranked_results(exam)
        context["ranked_rows"] = ranked_rows
        context["summary"] = get_exam_report_summary(ranked_rows)
        context["active_nav"] = "exams"
        return context


class AdminExamLeaderboardView(AdminRequiredMixin, DetailView):
    """Dedicated admin leaderboard view for an examination."""

    model = Examination
    template_name = "exams/exam_leaderboard.html"
    context_object_name = "exam"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        exam = self.object
        ranked_rows = get_exam_ranked_results(exam)
        context["ranked_rows"] = ranked_rows
        context["summary"] = get_exam_report_summary(ranked_rows)
        context["active_nav"] = "exams"
        return context


class AdminAttemptDetailView(AdminRequiredMixin, View):
    """Allow admin to inspect a participant's individual answers and SQL queries."""

    template_name = "exams/attempt_detail.html"

    def get(self, request, exam_pk: int, attempt_uid):
        exam = get_object_or_404(Examination, pk=exam_pk)
        attempt = get_object_or_404(
            ExamAttempt.objects.select_related("participant", "examination", "result"),
            attempt_uid=attempt_uid,
            examination=exam,
        )
        attempt = sync_attempt_expiration(attempt)

        questions = list(exam.questions.order_by("display_order", "id"))
        answers_by_qid = {
            ans.question_id: ans for ans in attempt.answers.select_related("question")
        }

        answer_rows = [
            {
                "number": idx,
                "question": q,
                "answer": answers_by_qid.get(q.pk),
            }
            for idx, q in enumerate(questions, start=1)
        ]

        result = getattr(attempt, "result", None)
        completion_duration = (
            format_duration_seconds(result.completion_seconds) if result else "In Progress"
        )

        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "attempt": attempt,
                "participant": attempt.participant,
                "result": result,
                "completion_duration": completion_duration,
                "answer_rows": answer_rows,
                "active_nav": "exams",
            },
        )


class AdminExamResultsExportView(AdminRequiredMixin, View):
    """Export examination results as CSV or Excel (.xlsx)."""

    def get(self, request, pk: int):
        exam = get_object_or_404(Examination, pk=pk)
        export_format = request.GET.get("format", "csv").strip().lower()
        if export_format in {"xlsx", "excel"}:
            return build_results_excel_response(exam)
        return build_results_csv_response(exam)


class AdminToggleResultsReleaseView(AdminRequiredMixin, View):
    """Toggle whether participants can view the examination leaderboard."""

    def post(self, request, pk: int):
        exam = get_object_or_404(Examination, pk=pk)
        exam.results_released = not exam.results_released
        exam.save(update_fields=["results_released", "updated_at"])
        if exam.results_released:
            messages.success(
                request,
                f'Leaderboard results for "{exam.title}" are now visible to participants.',
            )
        else:
            messages.info(
                request,
                f'Leaderboard results for "{exam.title}" are now hidden from participants (unless closed).',
            )
        next_url = request.POST.get("next", "")
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}
        ):
            return redirect(next_url)
        return redirect("exams:exam_results", pk=exam.pk)


class ExaminationCloseView(AdminRequiredMixin, View):
    """Close an examination so no new attempts can start and leaderboards open."""

    def post(self, request, pk: int):
        exam = get_object_or_404(Examination, pk=pk)
        close_examination(examination=exam)
        messages.info(
            request,
            f'Examination "{exam.title}" has been closed. Leaderboard is now visible to participants.',
        )
        return redirect("exams:exam_detail", pk=exam.pk)

