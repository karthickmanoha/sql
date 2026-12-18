from django.urls import path

from .views import (
    AttemptResultView,
    ExamEntryView,
    ExamLeaderboardView,
    ExamWorkspaceView,
    ExecuteQueryAPIView,
    FinishExamView,
    SubmitAnswerAPIView,
)

app_name = "attempts"

urlpatterns = [
    path("exam/<uuid:share_token>/", ExamEntryView.as_view(), name="exam_entry"),
    path(
        "exam/<uuid:share_token>/leaderboard/",
        ExamLeaderboardView.as_view(),
        name="leaderboard",
    ),
    path("attempt/<uuid:attempt_uid>/", ExamWorkspaceView.as_view(), name="workspace"),
    path(
        "attempt/<uuid:attempt_uid>/questions/<int:question_id>/execute/",
        ExecuteQueryAPIView.as_view(),
        name="execute_query",
    ),
    path(
        "attempt/<uuid:attempt_uid>/questions/<int:question_id>/submit/",
        SubmitAnswerAPIView.as_view(),
        name="submit_answer",
    ),
    path(
        "attempt/<uuid:attempt_uid>/finish/",
        FinishExamView.as_view(),
        name="finish_exam",
    ),
    path(
        "attempt/<uuid:attempt_uid>/result/",
        AttemptResultView.as_view(),
        name="result",
    ),
]
