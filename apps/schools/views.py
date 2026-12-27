from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.core.decorators import role_required
from apps.core.services import attendance_for_exam, record_audit
from apps.duels.models import Duel
from apps.exams.models import Exam, ExamAttempt
from .forms import SchoolSettingsForm, ClassGroupForm, SubjectForm, AcademicYearForm, SchoolForm, EnrollmentForm, TeacherAssignmentForm, ParentLinkForm
from .models import School, AcademicYear, ClassGroup, Subject, Enrollment, SchoolSettings, TeacherAssignment, ParentLink
from .services import school_stats, attendance_summary, exam_trend


def _school(request, required=True):
    if request.user.is_superuser:
        school_id = request.GET.get('school') or request.POST.get('school')
        if school_id:
            return get_object_or_404(School, pk=school_id)
        if required:
            return School.objects.order_by('id').first()
        return None
    if request.user.school:
        return request.user.school
    if request.user.role in ('moderator', 'support_agent', 'finance_admin'):
        return None
    raise PermissionDenied


@login_required
def dashboard_view(request):
    school = _school(request, required=False)
    stats = school_stats(school)
    attendance = attendance_summary(school)
    exams = Exam.objects.select_related('subject', 'class_group', 'school')
    duels = Duel.objects.select_related('challenger_school', 'opponent_school')
    if school:
        exams = exams.filter(school=school)
        duels = duels.filter(challenger_school=school) | duels.filter(opponent_school=school)
    recent_exams = exams[:6]
    recent_attempts = ExamAttempt.objects.select_related('student', 'exam').filter(status__in=['submitted', 'auto_submitted'])
    if school:
        recent_attempts = recent_attempts.filter(exam__school=school)
    recent_attempts = recent_attempts[:6]
    trend = exam_trend(school)
    max_average = max([item['average'] for item in trend] + [1])
    for index, item in enumerate(trend):
        item['chart_x'] = index * 100 / max(len(trend) - 1, 1)
        item['chart_y'] = 150 - (item['average'] / max_average) * 120
    points = ' '.join(f"{item['chart_x']:.1f},{item['chart_y']:.1f}" for item in trend)
    city_schools = School.objects.filter(is_active=True).order_by('-rating')[:6]
    return render(request, 'schools/dashboard.html', {
        'school': school, 'stats': stats, 'attendance': attendance, 'recent_exams': recent_exams,
        'recent_attempts': recent_attempts, 'trend': trend, 'trend_points': points,
        'city_schools': city_schools, 'duels': duels[:4],
    })


@role_required('superadmin')
def schools_view(request):
    schools = School.objects.annotate(member_count=Count('members'))
    return render(request, 'schools/schools.html', {'schools': schools})


@login_required
def school_public_detail_view(request, school_id):
    """Public, non-academic school card used by the Duel City map."""
    school = get_object_or_404(School, pk=school_id, is_active=True)
    return render(request, 'schools/public_detail.html', {'school': school})


@role_required('superadmin', 'school_admin')
def school_detail_view(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    if not request.user.is_superuser and school != request.user.school:
        raise PermissionDenied
    classes = school.classes.select_related('academic_year').prefetch_related('enrollments')
    subjects = school.subjects.all()
    exams = school.exams.all()[:8]
    return render(request, 'schools/school_detail.html', {'school': school, 'classes': classes, 'subjects': subjects, 'exams': exams, 'member_count': school.members.count()})


@role_required('superadmin', 'school_admin')
def enrollments_view(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    if not request.user.is_superuser and school != request.user.school:
        raise PermissionDenied
    enrollments = Enrollment.objects.filter(class_group__school=school, student__school=school).select_related(
        'student', 'class_group', 'academic_year'
    ).order_by('academic_year__name', 'class_group__name', 'student__first_name')
    return render(request, 'schools/enrollments.html', {'school': school, 'enrollments': enrollments})


@role_required('superadmin', 'school_admin')
def enrollment_create_view(request):
    school = _school(request)
    form = EnrollmentForm(request.POST or None, school=school)
    if request.method == 'POST' and form.is_valid():
        enrollment = form.save()
        record_audit(request, 'school.enrollment_created', enrollment, f'O‘quvchi sinfga biriktirildi: {enrollment.student.username}')
        messages.success(request, 'O‘quvchi sinfga biriktirildi.')
        return redirect('enrollments', school_id=school.id)
    return render(request, 'schools/form.html', {
        'form': form, 'title': 'O‘quvchini sinfga biriktirish', 'school': school,
    })


@role_required('superadmin', 'school_admin')
@require_POST
def enrollment_toggle_view(request, enrollment_id):
    enrollment = get_object_or_404(Enrollment.objects.select_related('class_group', 'student'), pk=enrollment_id)
    if not request.user.is_superuser and (
        enrollment.class_group.school_id != request.user.school_id
        or enrollment.student.school_id != request.user.school_id
    ):
        raise PermissionDenied
    enrollment.is_active = not enrollment.is_active
    enrollment.save(update_fields=['is_active'])
    record_audit(request, 'school.enrollment_toggled', enrollment, f'{enrollment.student.username} faollik holati: {enrollment.is_active}')
    return redirect('enrollments', school_id=enrollment.class_group.school_id)


@role_required('superadmin', 'school_admin')
def relationships_view(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    if not request.user.is_superuser and school != request.user.school:
        raise PermissionDenied
    teacher_form = TeacherAssignmentForm(school=school)
    parent_form = ParentLinkForm(school=school)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'teacher':
            teacher_form = TeacherAssignmentForm(request.POST, school=school)
            if teacher_form.is_valid():
                assignment, _ = TeacherAssignment.objects.get_or_create(
                    teacher=teacher_form.cleaned_data['teacher'],
                    class_group=teacher_form.cleaned_data['class_group'],
                    subject=teacher_form.cleaned_data['subject'],
                )
                record_audit(request, 'school.teacher_assigned', assignment, f'{assignment.teacher.username} ustoz biriktirildi')
                messages.success(request, 'Ustoz biriktirildi.')
                return redirect('relationships', school_id=school.id)
        elif action == 'parent':
            parent_form = ParentLinkForm(request.POST, school=school)
            if parent_form.is_valid():
                link, _ = ParentLink.objects.get_or_create(
                    parent=parent_form.cleaned_data['parent'],
                    student=parent_form.cleaned_data['student'],
                    defaults={'created_by': request.user},
                )
                record_audit(request, 'school.parent_linked', link, f'{link.parent.username} ota-ona bog‘landi')
                messages.success(request, 'Bog‘lanish saqlandi.')
                return redirect('relationships', school_id=school.id)
        else:
            raise PermissionDenied
    assignments = TeacherAssignment.objects.filter(class_group__school=school).select_related('teacher', 'class_group', 'subject')
    links = ParentLink.objects.filter(student__school=school).select_related('parent', 'student')
    return render(request, 'schools/relationships.html', {
        'school': school, 'teacher_form': teacher_form, 'parent_form': parent_form,
        'assignments': assignments, 'links': links,
    })


@role_required('superadmin', 'school_admin')
def school_update_view(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    if not request.user.is_superuser and school != request.user.school:
        raise PermissionDenied
    form = SchoolForm(request.POST or None, request.FILES or None, instance=school)
    if request.method == 'POST' and form.is_valid():
        form.save()
        record_audit(request, 'school.updated', school, 'Maktab profili yangilandi')
        messages.success(request, 'Maktab profili saqlandi.')
        return redirect('school_detail', school_id=school.id)
    return render(request, 'schools/school_form.html', {'form': form, 'school': school})


@role_required('superadmin', 'school_admin')
def school_settings_view(request):
    school = _school(request)
    if not school:
        raise PermissionDenied
    settings, _ = SchoolSettings.objects.get_or_create(school=school)
    form = SchoolSettingsForm(request.POST or None, instance=settings)
    if request.method == 'POST' and form.is_valid():
        form.save()
        record_audit(request, 'school.settings_updated', school, 'Maktab sozlamalari yangilandi')
        messages.success(request, 'Sozlamalar saqlandi.')
        return redirect('school_settings')
    return render(request, 'schools/settings.html', {'form': form, 'school': school})


@role_required('superadmin', 'school_admin')
def class_create_view(request):
    school = _school(request)
    form = ClassGroupForm(request.POST or None, school=school)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        record_audit(request, 'school.class_created', obj, f'Sinf yaratildi: {obj.name}')
        return redirect('school_detail', school_id=school.id)
    return render(request, 'schools/form.html', {'form': form, 'title': 'Yangi sinf', 'school': school})


@role_required('superadmin', 'school_admin')
def subject_create_view(request):
    school = _school(request)
    form = SubjectForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        record_audit(request, 'school.subject_created', obj, f'Fan yaratildi: {obj.name}')
        return redirect('school_detail', school_id=school.id)
    return render(request, 'schools/form.html', {'form': form, 'title': 'Yangi fan', 'school': school})


@role_required('superadmin', 'school_admin')
def academic_year_create_view(request):
    school = _school(request)
    form = AcademicYearForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        if obj.is_current:
            school.academic_years.exclude(pk=obj.pk).update(is_current=False)
        obj.save()
        record_audit(request, 'school.year_created', obj, f'O‘quv yili yaratildi: {obj.name}')
        return redirect('school_detail', school_id=school.id)
    return render(request, 'schools/form.html', {'form': form, 'title': 'Yangi o‘quv yili', 'school': school})


@role_required('superadmin', 'school_admin')
@require_POST
def class_promote_view(request, class_id):
    old = get_object_or_404(ClassGroup, pk=class_id)
    if not request.user.is_superuser and old.school_id != request.user.school_id:
        raise PermissionDenied
    target_year = get_object_or_404(AcademicYear, pk=request.POST.get('academic_year'), school=old.school)
    new_name = request.POST.get('new_name', '').strip()
    if not new_name:
        messages.error(request, 'Yangi sinf nomini kiriting.')
        return redirect('school_detail', school_id=old.school_id)
    if old.is_archived or target_year.pk == old.academic_year_id:
        messages.error(request, 'Sinfni boshqa o‘quv yiliga ko‘chirish kerak.')
        return redirect('school_detail', school_id=old.school_id)
    active_enrollments = list(old.enrollments.filter(
        is_active=True, student__school=old.school,
    ).select_related('student'))
    with transaction.atomic():
        new_class, _ = ClassGroup.objects.get_or_create(
            school=old.school, academic_year=target_year, name=new_name,
            defaults={'grade': old.grade + 1},
        )
        for enrollment in active_enrollments:
            Enrollment.objects.update_or_create(
                student=enrollment.student, academic_year=target_year,
                defaults={'class_group': new_class, 'is_active': True},
            )
            # Keep the old row as an archive, but do not count it as active in
            # the old class or in attendance calculations.
            enrollment.is_active = False
            enrollment.save(update_fields=['is_active'])
        old.is_archived = True
        old.save(update_fields=['is_archived'])
    record_audit(request, 'school.class_promoted', old, f'{old.name} → {new_name} ({target_year.name})')
    messages.success(request, 'Sinf keyingi yilga ko‘chirildi; eski natijalar saqlandi.')
    return redirect('school_detail', school_id=old.school_id)


@role_required('superadmin', 'school_admin')
@require_POST
def graduate_archive_view(request, class_id):
    class_group = get_object_or_404(ClassGroup, pk=class_id)
    if not request.user.is_superuser and class_group.school_id != request.user.school_id:
        raise PermissionDenied
    class_group.enrollments.filter(student__school=class_group.school).update(is_active=False)
    class_group.is_archived = True
    class_group.save(update_fields=['is_archived'])
    record_audit(request, 'school.graduates_archived', class_group, 'Bitiruvchilar arxivlandi')
    messages.success(request, 'Bitiruvchilar arxivlandi. Natijalar o‘chilmadi.')
    return redirect('school_detail', school_id=class_group.school_id)
