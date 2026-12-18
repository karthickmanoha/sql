from django.contrib import admin

from .models import ExamAttempt, ExamResult, Participant, ParticipantAnswer


@admin.register(Participant)
class ParticipantAdmin(admin.ModelAdmin):
    list_display = ("full_name", "session_key", "created_at")
    search_fields = ("full_name", "normalized_name")


@admin.register(ExamAttempt)
class ExamAttemptAdmin(admin.ModelAdmin):
    list_display = ("participant", "examination", "status", "started_at", "expires_at", "completed_at")
    list_filter = ("status", "examination")
    readonly_fields = ("attempt_uid",)


@admin.register(ParticipantAnswer)
class ParticipantAnswerAdmin(admin.ModelAdmin):
    list_display = ("attempt", "question", "is_correct", "marks_awarded", "submitted_at")
    list_filter = ("is_correct",)


@admin.register(ExamResult)
class ExamResultAdmin(admin.ModelAdmin):
    list_display = ("participant", "examination", "marks_obtained", "total_marks", "percentage", "completion_seconds")
    list_filter = ("examination",)
