"""Small, dependency-free services shared by the platform modules."""
from decimal import Decimal
import json

from django.utils import timezone


def client_ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '')


def record_audit(request, action, obj=None, description='', metadata=None):
    """Write a tamper-evident audit entry using the platform's hash chain."""
    from apps.audit.models import AuditLog
    from apps.audit.services import append_audit
    school = None
    if obj is not None:
        # Derive the tenant from the object first.  A superuser may have a
        # default school of their own, which must not be attached to another
        # school's audit event.
        if obj.__class__.__name__ == 'School':
            school = obj
        else:
            school = getattr(obj, 'school', None)
        if school is None and hasattr(obj, 'exam'):
            school = getattr(obj.exam, 'school', None)
        if school is None and hasattr(obj, 'subscription'):
            school = getattr(obj.subscription, 'school', None)
        if school is None and hasattr(obj, 'challenger_school'):
            school = obj.challenger_school
        if school is None and hasattr(obj, 'class_group'):
            school = getattr(obj.class_group, 'school', None)
        if school is None and hasattr(obj, 'academic_year'):
            school = getattr(obj.academic_year, 'school', None)
        if school is None and hasattr(obj, 'student'):
            school = getattr(obj.student, 'school', None)
    # Only actions without an object inherit the actor's tenant.  Global
    # objects such as LeagueSeason must remain school-less rather than being
    # accidentally attached to a superuser's default school.
    if school is None and obj is None and request.user.is_authenticated:
        school = getattr(request.user, 'school', None)
    return append_audit(
        actor=request.user if request.user.is_authenticated else None,
        school=school,
        action=action,
        obj=obj,
        description=description,
        ip_address=client_ip(request),
        metadata=metadata or {},
    )


def attendance_for_exam(exam):
    """Return participation and the configurable 95% rule result.

    An approved excuse removes a student from the denominator only when that
    student did not submit the exam.  A student who both submitted and has an
    approved excuse is still a participant; otherwise an excuse could hide a
    real attempt from the attendance statistics.
    """
    from apps.exams.models import ExamAttempt, AbsenceExcuse
    from apps.schools.models import Enrollment

    enrollments = Enrollment.objects.filter(
        class_group=exam.class_group,
        academic_year=exam.academic_year,
        is_active=True,
        class_group__school=exam.school,
        student__school=exam.school,
    )
    enrolled_ids = set(enrollments.values_list('student_id', flat=True))
    attempted_ids = set(ExamAttempt.objects.filter(
        exam=exam,
        student_id__in=enrolled_ids,
        status__in=[ExamAttempt.Status.SUBMITTED, ExamAttempt.Status.AUTO_SUBMITTED],
    ).values_list('student_id', flat=True).distinct())

    settings = getattr(exam.school, 'settings', None)
    approved_ids = set()
    if settings is None or settings.allow_excused_absence:
        approved_ids = set(AbsenceExcuse.objects.filter(
            exam=exam,
            status=AbsenceExcuse.Status.APPROVED,
            student_id__in=enrolled_ids,
        ).values_list('student_id', flat=True))

    # Only a genuine absence is excused.  An attempted student remains in the
    # denominator even if an excuse was approved later.
    excused_ids = approved_ids - attempted_ids
    eligible_ids = enrolled_ids - excused_ids
    attempted = len(attempted_ids & eligible_ids)
    eligible_total = len(eligible_ids)
    percent = Decimal(attempted * 100) / Decimal(eligible_total) if eligible_total else Decimal('0')
    threshold = settings.attendance_threshold if settings else Decimal('95')
    applies = eligible_total > 0 and percent < threshold
    return {
        'total': len(enrolled_ids),
        'eligible_total': eligible_total,
        'excused': len(excused_ids),
        'attempted': attempted,
        'percent': percent.quantize(Decimal('0.1')),
        'threshold': threshold,
        'applies': applies,
        'penalty': settings.attendance_penalty if settings else Decimal('0'),
    }


def calculate_elo(rating, opponent_rating, score):
    """Elo update; score is 0, 0.5 or 1."""
    expected = 1 / (1 + 10 ** ((opponent_rating - rating) / 400))
    return int(round(rating + 24 * (score - expected)))


def json_safe(value):
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def audit_payload(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=json_safe, separators=(',', ':'))


def now():
    return timezone.now()
