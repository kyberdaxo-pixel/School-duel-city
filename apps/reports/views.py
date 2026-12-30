from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.decorators import role_required
from apps.billing.features import feature_required, locked_message, user_has_feature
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
    if request.user.role == 'teacher' and not user_has_feature(request.user, 'exports'):
        messages.error(request, locked_message(request.user, 'exports'))
        return redirect('dashboard')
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
@feature_required('exports')
def export_xlsx_view(request, exam_id):
    exam = _exam(request, exam_id)
    settings = getattr(exam.school, 'settings', None)
    if settings and not settings.export_enabled:
        raise PermissionDenied
    return export_xlsx(exam)


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('exports')
def export_pdf_view(request, exam_id):
    exam = _exam(request, exam_id)
    settings = getattr(exam.school, 'settings', None)
    if settings and not settings.export_enabled:
        raise PermissionDenied
    return export_pdf(exam)


@login_required
def my_results_view(request):
    """Student sees only his own results; parents see their children's."""
    from apps.exams.models import ExamAttempt
    if request.user.role == 'student':
        attempts = request.user.exam_attempts.select_related('exam', 'exam__subject', 'exam__class_group')
    elif request.user.role == 'parent':
        child_ids = request.user.children_links.values_list('student_id', flat=True)
        attempts = ExamAttempt.objects.filter(student_id__in=child_ids).select_related('exam', 'exam__subject', 'exam__class_group', 'student')
    else:
        attempts = ExamAttempt.objects.none()
    return render(request, 'reports/my_results.html', {'attempts': attempts[:200]})


@login_required
@feature_required('detailed_analysis')
def my_attempt_detail_view(request, attempt_id):
    """Per-question breakdown of one attempt (where mistakes were made)."""
    from apps.exams.models import ExamAttempt
    from apps.schools.services import student_attempt_breakdown
    attempt_qs = ExamAttempt.objects.select_related('exam', 'exam__subject', 'exam__class_group', 'student')
    if request.user.role == 'student':
        attempt_qs = attempt_qs.filter(student=request.user)
    elif request.user.role == 'parent':
        attempt_qs = attempt_qs.filter(student_id__in=request.user.children_links.values_list('student_id', flat=True))
    elif request.user.is_superuser:
        pass
    elif request.user.school_id:
        attempt_qs = attempt_qs.filter(exam__school=request.user.school)
    else:
        raise PermissionDenied
    attempt = get_object_or_404(attempt_qs, pk=attempt_id)
    breakdown = student_attempt_breakdown(attempt)
    return render(request, 'reports/my_attempt_detail.html', {
        'attempt': attempt, 'breakdown': breakdown,
        'wrong_count': sum(1 for row in breakdown if not row['is_correct']),
    })
