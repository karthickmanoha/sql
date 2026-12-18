from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from .models import Examination, Question, QuestionDataset
from .utils import format_json_pretty, validate_expected_output_payload


class ExaminationForm(forms.ModelForm):
    """Form for creating and editing SQL examinations."""

    class Meta:
        model = Examination
        fields = [
            "title",
            "description",
            "instructions",
            "duration_minutes",
            "total_marks",
            "start_time",
            "end_time",
            "status",
            "results_released",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., PostgreSQL Joins & Subqueries Assessment",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": "Brief summary of topics covered in this examination.",
                }
            ),
            "instructions": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                    "placeholder": "Rules and instructions shown to participants before starting.",
                }
            ),
            "duration_minutes": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "min": 1,
                    "placeholder": "60",
                }
            ),
            "total_marks": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "min": "0",
                    "step": "0.5",
                    "placeholder": "100",
                }
            ),
            "start_time": forms.DateTimeInput(
                attrs={
                    "class": "form-control",
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),
            "end_time": forms.DateTimeInput(
                attrs={
                    "class": "form-control",
                    "type": "datetime-local",
                },
                format="%Y-%m-%dT%H:%M",
            ),
            "status": forms.Select(attrs={"class": "form-select"}),
            "results_released": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }
        help_texts = {
            "start_time": "Optional. Leave blank if participants can start anytime while published.",
            "end_time": "Optional. Leave blank for no fixed closing date/time.",
            "results_released": "Allow participants to view the leaderboard once completed or closed.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for dt_field in ("start_time", "end_time"):
            self.fields[dt_field].input_formats = [
                "%Y-%m-%dT%H:%M",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M",
            ]


class QuestionForm(forms.ModelForm):
    """Form for creating and editing an SQL question."""

    expected_output_json = forms.CharField(
        required=False,
        label="Expected Output (JSON)",
        widget=forms.Textarea(
            attrs={
                "class": "form-control font-monospace",
                "rows": 6,
                "placeholder": '{\n  "columns": ["id", "name"],\n  "rows": [[1, "Alice"]]\n}',
            }
        ),
        help_text=(
            "Optional during creation if you plan to generate it using 'Preview & Test Question'. "
            'Format: {"columns": [...], "rows": [[...]]}.'
        ),
    )

    class Meta:
        model = Question
        fields = [
            "title",
            "description",
            "dialect",
            "marks",
            "display_order",
            "order_matters",
            "reference_sql",
        ]
        widgets = {
            "title": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Top 3 Customers by Total Order Amount",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                    "placeholder": "Describe the problem statement, required columns, and edge cases.",
                }
            ),
            "dialect": forms.Select(attrs={"class": "form-select"}),
            "marks": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "min": "0.01",
                    "step": "0.5",
                    "placeholder": "10",
                }
            ),
            "display_order": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "min": "1",
                }
            ),
            "order_matters": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "reference_sql": forms.Textarea(
                attrs={
                    "class": "form-control font-monospace sql-editor-textarea",
                    "rows": 6,
                    "placeholder": "SELECT c.id, c.name FROM customers c ...;",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.expected_output:
            self.initial["expected_output_json"] = format_json_pretty(
                self.instance.expected_output
            )

    def clean_expected_output_json(self) -> dict:
        raw = self.cleaned_data.get("expected_output_json", "")
        try:
            return validate_expected_output_payload(raw)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc


class QuestionDatasetForm(forms.ModelForm):
    """Form for a question's table creation DDL and sample data DML."""

    class Meta:
        model = QuestionDataset
        fields = ["schema_sql", "seed_sql", "display_order"]
        widgets = {
            "schema_sql": forms.Textarea(
                attrs={
                    "class": "form-control font-monospace sql-editor-textarea",
                    "rows": 6,
                    "placeholder": "CREATE TABLE departments (\n  id INT PRIMARY KEY,\n  name VARCHAR(100) NOT NULL\n);",
                }
            ),
            "seed_sql": forms.Textarea(
                attrs={
                    "class": "form-control font-monospace sql-editor-textarea",
                    "rows": 5,
                    "placeholder": "INSERT INTO departments (id, name) VALUES (1, 'Engineering'), (2, 'Sales');",
                }
            ),
            "display_order": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "min": "1",
                }
            ),
        }


class BaseQuestionDatasetFormSet(BaseInlineFormSet):
    """Ensure at least one active dataset with schema_sql is provided."""

    def clean(self) -> None:
        super().clean()
        if any(self.errors):
            return

        active_forms = 0
        for form in self.forms:
            if not form.cleaned_data:
                continue
            if form.cleaned_data.get("DELETE"):
                continue
            if form.cleaned_data.get("schema_sql", "").strip():
                active_forms += 1

        if active_forms == 0:
            raise forms.ValidationError(
                "Please provide at least one dataset with table creation SQL."
            )


QuestionDatasetFormSet = inlineformset_factory(
    Question,
    QuestionDataset,
    form=QuestionDatasetForm,
    formset=BaseQuestionDatasetFormSet,
    extra=1,
    can_delete=True,
)

