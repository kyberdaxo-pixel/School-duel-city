from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render

from apps.core.decorators import role_required
from apps.core.services import attendance_for_exam
from apps.exams.models import Exam
from apps.schools.services import school_stats, attendance_summary, exam_trend
from .services import exam_rows, weak_topics, export_xlsx, export_pdf


def _exam(request, exam_id):
    exam = get_object_or_404(Exam.objects.select_related('school', 'subject', 'class_group', 'academic_year'), pk=exam_id)
    if not request.user.is_superuser and exam.school_id != request.user.school_id:
        raise PermissionDenied
    return exam


@role_required('superadmin', 'school_admin', 'teacher')
def reports_view(request):
    school = request.user.school
    exams = Exam.objects.select_related('school', 'class_group', 'subject')
    if not request.user.is_superuser:
        exams = exams.filter(school=school)
    selected = _exam(request, request.GET['exam']) if request.GET.get('exam') else exams.first()
    rows = exam_rows(selected) if selected else []
    topics = weak_topics(selected) if selected else []
    attendance = attendance_for_exam(selected) if selected else None
    return render(request, 'reports/reports.html', {
        'exams': exams[:100], 'selected': selected, 'rows': rows, 'topics': topics,
        'attendance': attendance, 'stats': school_stats(school if not request.user.is_superuser else None),
        'attendance_summary': attendance_summary(school if not request.user.is_superuser else None),
        'trend': exam_trend(school if not request.user.is_superuser else None),
    })


@role_required('superadmin', 'school_admin', 'teacher')
def export_xlsx_view(request, exam_id):
    exam = _exam(request, exam_id)
    settings = getattr(exam.school, 'settings', None)
    if settings and not settings.export_enabled:
        raise PermissionDenied
    return export_xlsx(exam)


@role_required('superadmin', 'school_admin', 'teacher')
def export_pdf_view(request, exam_id):
    exam = _exam(request, exam_id)
    settings = getattr(exam.school, 'settings', None)
    if settings and not settings.export_enabled:
        raise PermissionDenied
    return export_pdf(exam)
