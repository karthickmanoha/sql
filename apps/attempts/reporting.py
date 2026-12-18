"""Leaderboard ranking, admin report aggregation, and CSV/Excel exports."""
import csv
from decimal import Decimal
import io

from django.http import HttpResponse
from django.utils import timezone
from django.utils.text import slugify
import openpyxl
from openpyxl.styles import Font, PatternFill

from apps.exams.models import Examination

from .models import ExamAttempt
from .services import sync_attempt_expiration
from .utils import format_duration_seconds


def is_leaderboard_visible_to_participant(examination: Examination) -> bool:
    """
    Participants can view the leaderboard once the exam closes, its end_time passes,
    or the administrator releases results.
    """
    if examination.results_released:
        return True
    if examination.status == Examination.Status.CLOSED:
        return True
    if examination.end_time and timezone.now() >= examination.end_time:
        return True
    return False


def _sync_expired_attempts(examination: Examination) -> None:
    """Finalize any in-progress attempts whose server deadline has already passed."""
    now = timezone.now()
    expired_attempts = examination.attempts.filter(
        status=ExamAttempt.Status.IN_PROGRESS,
        expires_at__lte=now,
    )
    for attempt in expired_attempts:
        sync_attempt_expiration(attempt)


def get_exam_ranked_results(examination: Examination) -> list[dict]:
    """
    Return all participants/attempts for an examination with automated rankings.

    Completed attempts are ranked by highest marks_obtained first, using
    completion_seconds as tie-breaker (fastest completion ranks higher).
    Active in-progress attempts are included afterward with rank=None.
    """
    _sync_expired_attempts(examination)

    attempts = list(
        examination.attempts.select_related("participant", "result").all()
    )

    completed_rows: list[dict] = []
    in_progress_rows: list[dict] = []

    for attempt in attempts:
        result = getattr(attempt, "result", None)
        if attempt.status in (
            ExamAttempt.Status.SUBMITTED,
            ExamAttempt.Status.TIMED_OUT,
        ) and result is not None:
            completed_rows.append(
                {
                    "attempt": attempt,
                    "participant": attempt.participant,
                    "participant_name": attempt.participant.full_name,
                    "started_at": attempt.started_at,
                    "completed_at": attempt.completed_at,
                    "completion_seconds": result.completion_seconds,
                    "completion_duration": format_duration_seconds(
                        result.completion_seconds
                    ),
                    "marks_obtained": result.marks_obtained,
                    "total_marks": result.total_marks,
                    "percentage": result.percentage,
                    "correct_count": result.correct_count,
                    "incorrect_count": result.incorrect_count,
                    "status": attempt.status,
                    "status_display": attempt.get_status_display(),
                    "is_completed": True,
                }
            )
        else:
            in_progress_rows.append(
                {
                    "attempt": attempt,
                    "participant": attempt.participant,
                    "participant_name": attempt.participant.full_name,
                    "started_at": attempt.started_at,
                    "completed_at": attempt.completed_at,
                    "completion_seconds": None,
                    "completion_duration": "In Progress",
                    "marks_obtained": Decimal("0.00"),
                    "total_marks": examination.total_marks,
                    "percentage": Decimal("0.00"),
                    "correct_count": 0,
                    "incorrect_count": 0,
                    "status": attempt.status,
                    "status_display": attempt.get_status_display(),
                    "is_completed": False,
                }
            )

    completed_rows.sort(
        key=lambda row: (
            -row["marks_obtained"],
            row["completion_seconds"],
            row["completed_at"] or row["started_at"],
            row["attempt"].pk,
        )
    )

    for rank_idx, row in enumerate(completed_rows, start=1):
        row["rank"] = rank_idx

    in_progress_rows.sort(key=lambda row: (row["started_at"], row["attempt"].pk))
    for row in in_progress_rows:
        row["rank"] = None

    return completed_rows + in_progress_rows


def get_exam_report_summary(ranked_rows: list[dict]) -> dict:
    """Compute summary metrics from ranked examination rows."""
    completed = [r for r in ranked_rows if r["is_completed"]]
    total_participants = len(ranked_rows)
    completed_count = len(completed)

    if completed_count:
        avg_marks = (
            sum((r["marks_obtained"] for r in completed), Decimal("0.00"))
            / completed_count
        ).quantize(Decimal("0.01"))
        avg_pct = (
            sum((r["percentage"] for r in completed), Decimal("0.00"))
            / completed_count
        ).quantize(Decimal("0.01"))
        highest_marks = max(r["marks_obtained"] for r in completed)
    else:
        avg_marks = Decimal("0.00")
        avg_pct = Decimal("0.00")
        highest_marks = Decimal("0.00")

    return {
        "total_participants": total_participants,
        "completed_count": completed_count,
        "in_progress_count": total_participants - completed_count,
        "average_marks": avg_marks,
        "average_percentage": avg_pct,
        "highest_marks": highest_marks,
    }


def _safe_spreadsheet_value(value):
    """Neutralize leading formula characters to prevent CSV/Excel formula injection."""
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def _format_dt(dt) -> str:
    if not dt:
        return ""
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M:%S")


EXPORT_HEADERS = [
    "Rank",
    "Participant Name",
    "Status",
    "Start Time",
    "Completion Time",
    "Time Taken",
    "Marks Obtained",
    "Total Marks",
    "Percentage (%)",
]


def _row_to_export_values(row: dict) -> list:
    return [
        row["rank"] if row["rank"] is not None else "-",
        _safe_spreadsheet_value(row["participant_name"]),
        row["status_display"],
        _format_dt(row["started_at"]),
        _format_dt(row["completed_at"]),
        row["completion_duration"],
        float(row["marks_obtained"]),
        float(row["total_marks"]),
        float(row["percentage"]),
    ]


def build_results_csv_response(examination: Examination) -> HttpResponse:
    """Generate a downloadable CSV report of all examination results."""
    ranked_rows = get_exam_ranked_results(examination)
    filename = f"{slugify(examination.title) or 'exam'}-results.csv"

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")  # UTF-8 BOM for clean Excel opening

    writer = csv.writer(response)
    writer.writerow(EXPORT_HEADERS)
    for row in ranked_rows:
        writer.writerow(_row_to_export_values(row))

    return response


def build_results_excel_response(examination: Examination) -> HttpResponse:
    """Generate a downloadable XLSX workbook of all examination results."""
    ranked_rows = get_exam_ranked_results(examination)
    filename = f"{slugify(examination.title) or 'exam'}-results.xlsx"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Exam Results"

    header_fill = PatternFill(start_color="198754", end_color="198754", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.append(EXPORT_HEADERS)
    for col_idx in range(1, len(EXPORT_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for row in ranked_rows:
        ws.append(_row_to_export_values(row))

    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
