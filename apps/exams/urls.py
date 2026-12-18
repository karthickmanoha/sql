from django.urls import path

from .views import (
    AdminAttemptDetailView,
    AdminDashboardView,
    AdminExamLeaderboardView,
    AdminExamResultsExportView,
    AdminExamResultsView,
    AdminToggleResultsReleaseView,
    ExaminationCloseView,
    ExaminationCreateView,
    ExaminationDeleteView,
    ExaminationDetailView,
    ExaminationListView,
    ExaminationTogglePublishView,
    ExaminationUpdateView,
    QuestionCreateView,
    QuestionDeleteView,
    QuestionMoveView,
    QuestionPreviewView,
    QuestionReorderView,
    QuestionSaveExpectedOutputView,
    QuestionTestQueryView,
    QuestionUpdateView,
)

app_name = "exams"

urlpatterns = [
    path("dashboard/", AdminDashboardView.as_view(), name="dashboard"),
    path("exams/", ExaminationListView.as_view(), name="exam_list"),
    path("exams/create/", ExaminationCreateView.as_view(), name="exam_create"),
    path("exams/<int:pk>/", ExaminationDetailView.as_view(), name="exam_detail"),
    path("exams/<int:pk>/edit/", ExaminationUpdateView.as_view(), name="exam_edit"),
    path("exams/<int:pk>/delete/", ExaminationDeleteView.as_view(), name="exam_delete"),
    path(
        "exams/<int:pk>/toggle-publish/",
        ExaminationTogglePublishView.as_view(),
        name="exam_toggle_publish",
    ),
    path(
        "exams/<int:pk>/close/",
        ExaminationCloseView.as_view(),
        name="exam_close",
    ),
    # Leaderboard, Results & Exports
    path(
        "exams/<int:pk>/results/",
        AdminExamResultsView.as_view(),
        name="exam_results",
    ),
    path(
        "exams/<int:pk>/leaderboard/",
        AdminExamLeaderboardView.as_view(),
        name="exam_leaderboard",
    ),
    path(
        "exams/<int:pk>/results/export/",
        AdminExamResultsExportView.as_view(),
        name="exam_results_export",
    ),
    path(
        "exams/<int:pk>/toggle-results-release/",
        AdminToggleResultsReleaseView.as_view(),
        name="exam_toggle_results_release",
    ),
    path(
        "exams/<int:exam_pk>/results/<uuid:attempt_uid>/",
        AdminAttemptDetailView.as_view(),
        name="attempt_detail",
    ),
    # Question Management & Datasets
    path(
        "exams/<int:exam_pk>/questions/create/",
        QuestionCreateView.as_view(),
        name="question_create",
    ),
    path(
        "exams/<int:exam_pk>/questions/reorder/",
        QuestionReorderView.as_view(),
        name="question_reorder",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/edit/",
        QuestionUpdateView.as_view(),
        name="question_edit",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/delete/",
        QuestionDeleteView.as_view(),
        name="question_delete",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/move/<str:direction>/",
        QuestionMoveView.as_view(),
        name="question_move",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/preview/",
        QuestionPreviewView.as_view(),
        name="question_preview",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/test-query/",
        QuestionTestQueryView.as_view(),
        name="question_test_query",
    ),
    path(
        "exams/<int:exam_pk>/questions/<int:pk>/save-expected-output/",
        QuestionSaveExpectedOutputView.as_view(),
        name="question_save_expected_output",
    ),
]
