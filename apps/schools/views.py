from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.core.decorators import role_required
from apps.billing.features import feature_required, user_has_feature
from apps.core.services import attendance_for_exam, record_audit
from apps.duels.models import Duel
from apps.exams.models import Exam, ExamAttempt
from .forms import AddStudentForm, SchoolSettingsForm, ClassGroupForm, SubjectForm, AcademicYearForm, SchoolForm, EnrollmentForm, TeacherAssignmentForm, ParentLinkForm
from .models import School, AcademicYear, ClassGroup, Subject, Enrollment, SchoolSettings, TeacherAssignment, ParentLink
from .services import class_students, parse_student_rows, school_stats, attendance_summary, exam_trend, student_attempt_breakdown, teacher_classes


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
    query = request.GET.get('q', '').strip()
    if query:
        schools = schools.filter(name__icontains=query) | schools.filter(code__icontains=query)
    return render(request, 'schools/schools.html', {'schools': schools, 'query': query})


@role_required('superadmin')
def school_create_view(request):
    form = SchoolForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        school = form.save()
        SchoolSettings.objects.get_or_create(school=school)
        from apps.billing.features import sync_school_subscription
        sync_school_subscription(school)
        record_audit(request, 'school.created', school, f'Maktab yaratildi: {school.name}')
        messages.success(request, f'{school.name} yaratildi. Endi ichiga kirib foydalanuvchilar qo‘shing.')
        return redirect('school_detail', school_id=school.id)
    return render(request, 'schools/school_create.html', {'form': form})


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
    subjects = Subject.catalog_for_school(school)
    exams = school.exams.all()[:8]
    members = school.members.order_by('role', 'first_name', 'last_name')[:100]
    return render(request, 'schools/school_detail.html', {'school': school, 'classes': classes, 'subjects': subjects, 'exams': exams, 'member_count': school.members.count(), 'members': members})


@role_required('superadmin', 'school_admin')
@feature_required('enrollments')
def enrollments_view(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    if not request.user.is_superuser and school != request.user.school:
        raise PermissionDenied
    enrollments = Enrollment.objects.filter(class_group__school=school, student__school=school).select_related(
        'student', 'class_group', 'academic_year'
    ).order_by('academic_year__name', 'class_group__name', 'student__first_name')
    return render(request, 'schools/enrollments.html', {'school': school, 'enrollments': enrollments})


@role_required('superadmin', 'school_admin')
@feature_required('enrollments')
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
@feature_required('enrollments')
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
@feature_required('enrollments')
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
        from apps.billing.features import sync_school_subscription
        sync_school_subscription(school)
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
    preselected = None
    if request.user.is_superuser and request.GET.get('school'):
        preselected = get_object_or_404(School, pk=request.GET['school'])
    elif not request.user.is_superuser:
        preselected = request.user.school
    form = ClassGroupForm(request.POST or None, actor=request.user, school=preselected)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        # Directors are pinned to their own school whatever was posted.
        if not request.user.is_superuser:
            obj.school = request.user.school
        obj.save()
        record_audit(request, 'school.class_created', obj, f'Sinf yaratildi: {obj.name} ({obj.grade}-sinf) · {obj.school.name}')
        messages.success(request, f'{obj.school.name}da {obj.grade}-sinf “{obj.name}” yaratildi.')
        return redirect('school_detail', school_id=obj.school_id)
    return render(request, 'schools/class_form.html', {'form': form, 'title': 'Yangi sinf qo‘shish', 'school': preselected})


@role_required('superadmin', 'school_admin')
@require_POST
def class_delete_view(request, class_id):
    class_group = get_object_or_404(ClassGroup, pk=class_id)
    if not request.user.is_superuser and class_group.school_id != request.user.school_id:
        raise PermissionDenied
    from django.db.models import ProtectedError
    school_id = class_group.school_id
    name = class_group.name
    try:
        class_group.delete()
    except ProtectedError:
        messages.error(request, f'“{name}” sinfini o‘chirib bo‘lmaydi — unga imtihonlar biriktirilgan. Avval imtihonlarni o‘chiring.')
        return redirect('school_detail', school_id=school_id)
    record_audit(request, 'school.class_deleted', None, f'Sinf o‘chirildi: {name}')
    messages.success(request, f'“{name}” sinfi o‘chirildi.')
    return redirect('school_detail', school_id=school_id)


@role_required('superadmin')
@require_POST
def school_delete_view(request, school_id):
    """Superadmin can delete any school with all of its data."""
    school = get_object_or_404(School, pk=school_id)
    name = school.name
    record_audit(request, 'school.deleted', school, f'Maktab butunlay o‘chirildi: {name}')
    school.delete()
    messages.success(request, f'“{name}” maktabi va uning ma’lumotlari o‘chirildi.')
    return redirect('schools')


@role_required('superadmin', 'school_admin')
def subject_create_view(request):
    form = SubjectForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        obj = form.save(commit=False)
        if request.user.is_superuser:
            # Superadmin subjects are global: constant for every school.
            obj.school = None
            obj.is_global = True
            obj.save()
            record_audit(request, 'subject.global_created', obj, f'Global fan yaratildi: {obj.name}')
            messages.success(request, 'Fan barcha maktablar uchun qo‘shildi.')
            return redirect('subjects')
        school = _school(request)
        obj.school = school
        obj.is_global = False
        obj.save()
        record_audit(request, 'school.subject_created', obj, f'Fan yaratildi: {obj.name}')
        return redirect('school_detail', school_id=school.id)
    school = None if request.user.is_superuser else _school(request, required=False)
    return render(request, 'schools/form.html', {'form': form, 'title': 'Yangi fan', 'school': school})


@role_required('superadmin')
def subjects_view(request):
    """Superadmin fanlar katalogi: these subjects are constant for all schools."""
    subjects = Subject.objects.filter(is_global=True).annotate(usage=Count('exams'))
    local_count = Subject.objects.filter(is_global=False).count()
    return render(request, 'schools/subjects.html', {'subjects': subjects, 'local_count': local_count})


@role_required('superadmin', 'school_admin')
def subject_update_view(request, subject_id):
    subject = get_object_or_404(Subject, pk=subject_id)
    if subject.is_global and not request.user.is_superuser:
        raise PermissionDenied
    if not subject.is_global and not request.user.is_superuser and subject.school_id != request.user.school_id:
        raise PermissionDenied
    form = SubjectForm(request.POST or None, instance=subject)
    if request.method == 'POST' and form.is_valid():
        form.save()
        record_audit(request, 'subject.updated', subject, f'Fan tahrirlandi: {subject.name}')
        messages.success(request, 'Fan saqlandi.')
        return redirect('subjects' if subject.is_global else 'school_detail', school_id=subject.school_id) if not subject.is_global else redirect('subjects')
    return render(request, 'schools/form.html', {'form': form, 'title': 'Fanni tahrirlash', 'school': subject.school})


@role_required('superadmin', 'school_admin')
@require_POST
def subject_delete_view(request, subject_id):
    subject = get_object_or_404(Subject, pk=subject_id)
    if subject.is_global and not request.user.is_superuser:
        raise PermissionDenied
    if not subject.is_global and not request.user.is_superuser and subject.school_id != request.user.school_id:
        raise PermissionDenied
    from django.db.models import ProtectedError
    school_id = subject.school_id
    name = subject.name
    try:
        subject.delete()
    except ProtectedError:
        messages.error(request, f'“{name}” fani imtihonlarda ishlatilganligi uchun o‘chirib bo‘lmaydi.')
    else:
        record_audit(request, 'subject.deleted', None, f'Fan o‘chirildi: {name}')
        messages.success(request, 'Fan o‘chirildi.')
    return redirect('subjects') if subject.is_global else redirect('school_detail', school_id=school_id)


@role_required('superadmin', 'school_admin')
@feature_required('academic_ops')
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
@feature_required('academic_ops')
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
@feature_required('academic_ops')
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


# ---------------------------------------------------------------------------
# Teacher "Sinfim": own class students, manual add, Excel import, results.
# ---------------------------------------------------------------------------

def _teacher_class_or_404(request, class_id):
    class_group = get_object_or_404(ClassGroup, pk=class_id)
    if request.user.is_superuser:
        return class_group
    if request.user.role == 'teacher':
        allowed = teacher_classes(request.user)
        if not allowed.filter(pk=class_group.pk).exists():
            raise PermissionDenied
        return class_group
    if request.user.role == 'school_admin' and class_group.school_id == request.user.school_id:
        return class_group
    raise PermissionDenied


@login_required
def my_class_view(request):
    if request.user.role == 'teacher':
        classes = list(teacher_classes(request.user))
        selected = None
        if request.GET.get('class'):
            selected = _teacher_class_or_404(request, request.GET['class'])
        elif classes:
            selected = classes[0]
        assignments = request.user.teacher_assignments.select_related('subject', 'class_group')
    elif request.user.is_superuser or request.user.role == 'school_admin':
        school = _school(request, required=False)
        classes = list(school.classes.filter(is_archived=False)) if school else []
        selected = None
        if request.GET.get('class') and school:
            selected = _teacher_class_or_404(request, request.GET['class'])
        elif classes:
            selected = classes[0]
        assignments = []
    else:
        raise PermissionDenied
    students = class_students(selected) if selected else []
    subjects = request.user.teacher_assignments.select_related('subject').values_list('subject__name', flat=True) if request.user.role == 'teacher' else []
    from apps.schools.services import class_weak_topics
    return render(request, 'schools/my_class.html', {
        'classes': classes, 'selected_class': selected, 'students': students,
        'assignments': assignments, 'add_form': AddStudentForm(),
        'teacher_subjects': ', '.join(sorted(set(subjects))),
        'weak_topics': class_weak_topics(selected) if (selected and user_has_feature(request.user, 'weak_topics')) else [],
    })


@login_required
@require_POST
def my_class_add_student(request):
    class_group = _teacher_class_or_404(request, request.POST.get('class_group'))
    form = AddStudentForm(request.POST)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect(f'/sinfim/?class={class_group.pk}')
    from apps.accounts.services import create_user_with_password
    student, password = create_user_with_password(
        username=form.cleaned_data['username'] or None,
        first_name=form.cleaned_data['first_name'],
        last_name=form.cleaned_data['last_name'],
        email=form.cleaned_data['email'], role='student', school=class_group.school,
    )
    Enrollment.objects.update_or_create(
        student=student, academic_year=class_group.academic_year,
        defaults={'class_group': class_group, 'is_active': True},
    )
    record_audit(request, 'class.student_added', student, f'Sinfga qo‘lda qo‘shildi: {class_group.name}')
    request.session[f'generated_password_{student.pk}'] = password
    messages.success(request, f'{student.display_name} sinfga qo‘shildi (@{student.username}).')
    return redirect(f'/sinfim/?class={class_group.pk}')


@login_required
@require_POST
@feature_required('excel_import')
def my_class_import(request):
    """Teacher imports students of his class from Excel (ready logins/passwords ok)."""
    class_group = _teacher_class_or_404(request, request.POST.get('class_group'))
    uploaded = request.FILES.get('file')
    created = []
    errors = []
    if uploaded is None:
        errors.append('Fayl tanlanmagan.')
    else:
        from apps.accounts.excel_import import import_user_rows, parse_user_rows
        rows, parse_errors = parse_user_rows(uploaded)
        errors.extend(parse_errors)
        created, import_messages = import_user_rows(
            rows, school=class_group.school, fixed_class=class_group, fixed_role='student')
        errors.extend(import_messages)
        if created:
            record_audit(request, 'class.students_imported', class_group,
                         f'{len(created)} o‘quvchi Exceldan import qilindi ({class_group.name})')
    return render(request, 'schools/my_class_import_result.html', {
        'class_group': class_group, 'created': created, 'errors': errors,
        'students': class_students(class_group),
    })


@login_required
@feature_required('excel_import')
def my_class_import_template(request):
    if not (request.user.is_superuser or request.user.role in ('teacher', 'school_admin')):
        raise PermissionDenied
    from django.http import HttpResponse
    from apps.accounts.excel_import import build_import_template
    response = HttpResponse(build_import_template('students'),
                            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="sdc_student_import_template.xlsx"'
    return response


def _visible_student_for_teacher(request, student_id):
    student = get_object_or_404(User, pk=student_id, role='student')
    if request.user.is_superuser:
        return student
    if student.school_id != request.user.school_id:
        raise PermissionDenied
    if request.user.role == 'school_admin':
        return student
    if request.user.role == 'teacher':
        in_my_class = student.enrollments.filter(
            is_active=True, class_group__in=teacher_classes(request.user)).exists()
        in_my_subjects = student.exam_attempts.filter(
            exam__school=student.school,
            exam__subject__in=request.user.teacher_assignments.values_list('subject_id', flat=True),
        ).exists()
        if in_my_class or in_my_subjects:
            return student
        raise PermissionDenied
    if request.user.pk == student.pk:
        return student
    raise PermissionDenied


@login_required
def my_class_student_view(request, student_id):
    student = _visible_student_for_teacher(request, student_id)
    attempts = student.exam_attempts.select_related('exam', 'exam__subject', 'exam__class_group').filter(
        exam__school=student.school).order_by('-submitted_at')
    if request.user.role == 'teacher':
        subject_ids = request.user.teacher_assignments.values_list('subject_id', flat=True)
        class_ids = teacher_classes(request.user).values_list('pk', flat=True)
        attempts = attempts.filter(exam__subject_id__in=subject_ids) | attempts.filter(exam__class_group_id__in=class_ids)
        attempts = attempts.distinct()
    enrollments = student.enrollments.select_related('class_group', 'academic_year')
    return render(request, 'schools/my_class_student.html', {
        'student': student, 'attempts': attempts[:100], 'enrollments': enrollments,
    })


@login_required
def my_class_attempt_view(request, student_id, attempt_id):
    student = _visible_student_for_teacher(request, student_id)
    attempt = get_object_or_404(
        ExamAttempt.objects.select_related('exam', 'exam__subject', 'exam__class_group'),
        pk=attempt_id, student=student, exam__school=student.school,
    )
    if request.user.role == 'teacher':
        subject_ids = request.user.teacher_assignments.values_list('subject_id', flat=True)
        class_ids = teacher_classes(request.user).values_list('pk', flat=True)
        if attempt.exam.subject_id not in subject_ids and attempt.exam.class_group_id not in class_ids:
            raise PermissionDenied
    breakdown = student_attempt_breakdown(attempt)
    return render(request, 'schools/student_attempt.html', {
        'student': student, 'attempt': attempt, 'breakdown': breakdown,
        'wrong_count': sum(1 for row in breakdown if not row['is_correct']),
    })


@login_required
@feature_required('exports')
def class_report_xlsx_view(request):
    class_group = _teacher_class_or_404(request, request.GET.get('class'))
    from apps.reports.services import export_class_xlsx
    return export_class_xlsx(class_group)


@login_required
@feature_required('exports')
def class_report_pdf_view(request):
    class_group = _teacher_class_or_404(request, request.GET.get('class'))
    from apps.reports.services import export_class_pdf
    return export_class_pdf(class_group)


@role_required('teacher', 'school_admin')
def attendance_view(request):
    """Daily attendance journal for the teacher's class(es)."""
    from datetime import date as date_cls
    from apps.schools.models import Attendance, ClassGroup
    from apps.schools.services import class_students
    classes = list(teacher_classes(request.user)) if request.user.role == 'teacher' else (
        list(request.user.school.classes.filter(is_archived=False)) if request.user.school_id else [])
    if not classes and request.user.is_superuser:
        classes = list(ClassGroup.objects.select_related('school').order_by('school__name', 'grade', 'name')[:50])
    selected = None
    if request.GET.get('class'):
        selected = get_object_or_404(ClassGroup, pk=request.GET['class'])
    elif classes:
        selected = classes[0]
    try:
        day = date_cls.fromisoformat(request.GET.get('date') or '')
    except ValueError:
        day = date_cls.today()
    can_edit = request.user.role == 'teacher' or request.user.is_superuser
    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied
        selected = get_object_or_404(ClassGroup, pk=request.POST.get('class_group_id'))
        try:
            day = date_cls.fromisoformat(request.POST.get('date') or '')
        except ValueError:
            day = date_cls.today()
        for student in [e.student for e in class_students(selected)]:
            status = request.POST.get(f'status_{student.pk}')
            if status in dict(Attendance.Status.choices):
                Attendance.objects.update_or_create(
                    student=student, date=day,
                    defaults={'class_group': selected, 'status': status, 'marked_by': request.user})
        messages.success(request, f'Davomat saqlandi ({day}).')
        return redirect(f'/attendance/?class={selected.pk}&date={day.isoformat()}')
    students = [e.student for e in class_students(selected)] if selected else []
    records = {}
    if selected:
        records = {r.student_id: r.status for r in Attendance.objects.filter(class_group=selected, date=day)}
    present = sum(1 for v in records.values() if v == Attendance.Status.PRESENT)
    return render(request, 'schools/attendance.html', {
        'classes': classes, 'selected_class': selected, 'students': students,
        'records': records, 'day': day, 'can_edit': can_edit, 'present_count': present,
        'statuses': Attendance.Status.choices,
    })
