from django.contrib import admin

from .models import Examination, Question, QuestionDataset


class QuestionDatasetInline(admin.TabularInline):
    model = QuestionDataset
    extra = 1


@admin.register(Examination)
class ExaminationAdmin(admin.ModelAdmin):
    list_display = ("title", "status", "duration_minutes", "total_marks", "created_by", "created_at")
    list_filter = ("status", "results_released")
    search_fields = ("title", "description")
    readonly_fields = ("share_token", "created_at", "updated_at")


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("title", "examination", "dialect", "marks", "display_order", "order_matters")
    list_filter = ("dialect", "order_matters", "examination")
    search_fields = ("title", "description")
    inlines = [QuestionDatasetInline]
