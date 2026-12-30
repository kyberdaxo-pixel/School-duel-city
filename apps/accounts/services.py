"""Helpers for auto-generated credentials and class/subject change requests."""
import re
import secrets
import string
import unicodedata

from django.db import transaction
from django.utils import timezone

from .models import ProfileChangeRequest, User


def generate_temporary_password(length=14):
    """Return a strong random password the platform generates automatically."""
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length - 2)) + '!' + str(secrets.randbelow(9) + 1)


def _slugify_text(value):
    replacements = {
        'o‘': 'o', 'oʻ': 'o', 'o`': 'o', 'g‘': 'g', 'gʻ': 'g', 'g`': 'g',
        'sh': 'sh', 'ch': 'ch', "ʻ": '', '‘': '', '’': '', '`': '',
    }
    text = str(value or '').lower()
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('ascii')
    text = re.sub(r'[^a-z0-9]+', '', text)
    return text


def make_unique_username(first_name, last_name='', base=None):
    """Build a unique login from a person's name, e.g. ``ali.valiyev``."""
    if base:
        stem = _slugify_text(base) or 'user'
    else:
        first = _slugify_text(first_name) or 'user'
        last = _slugify_text(last_name)
        stem = f'{first}.{last}' if last else first
    username = stem[:140]
    counter = 1
    while User.objects.filter(username__iexact=username).exists():
        counter += 1
        suffix = str(counter)
        username = stem[:140 - len(suffix)] + suffix
    return username


def create_user_with_password(*, username=None, first_name='', last_name='', email='',
                              role=User.Role.STUDENT, school=None, phone='', telegram_chat_id=''):
    """Create a user with an auto-generated temporary password.

    Returns ``(user, plain_password)``; the user must change the password on
    first login (``must_change_password=True``).
    """
    password = generate_temporary_password()
    user = User(
        username=username or make_unique_username(first_name, last_name),
        first_name=first_name, last_name=last_name, email=email or '',
        role=role, school=school, phone=phone or '', telegram_chat_id=str(telegram_chat_id or ''),
        must_change_password=True,
    )
    user.set_password(password)
    user.save()
    return user, password


def current_class_and_subjects(user):
    """Snapshot of what a profile-change request would replace."""
    class_name = ''
    subjects = []
    if user.role == 'student':
        enrollment = user.enrollments.filter(is_active=True).select_related('class_group').first()
        if enrollment:
            class_name = enrollment.class_group.name
    elif user.role == 'teacher':
        assignments = list(user.teacher_assignments.select_related('class_group', 'subject'))
        classes = {a.class_group.name for a in assignments if a.class_group_id}
        class_name = ', '.join(sorted(classes))
        subjects = sorted({a.subject.name for a in assignments})
    return {'class_name': class_name, 'subjects': subjects}


@transaction.atomic
def apply_change_request(change_request, reviewer):
    """Apply an approved class/subject change. Idempotent: only pendings apply."""
    req = ProfileChangeRequest.objects.select_for_update().get(pk=change_request.pk)
    if req.status != ProfileChangeRequest.Status.PENDING:
        return False
    user = req.user
    if user.role == 'student' and req.change_class and req.requested_class_id:
        from apps.schools.models import Enrollment
        new_class = req.requested_class
        # One active enrolment per academic year: archive the others first.
        Enrollment.objects.filter(student=user).exclude(academic_year=new_class.academic_year).filter(is_active=True).update(is_active=False)
        Enrollment.objects.update_or_create(
            student=user, academic_year=new_class.academic_year,
            defaults={'class_group': new_class, 'is_active': True},
        )
    elif user.role == 'teacher':
        from apps.schools.models import TeacherAssignment
        if req.change_subjects:
            subjects = list(req.requested_subjects.all())
            if req.change_class and req.requested_class_id:
                new_class = req.requested_class
                TeacherAssignment.objects.filter(teacher=user).delete()
                for subject in subjects:
                    TeacherAssignment.objects.create(teacher=user, class_group=new_class, subject=subject)
            else:
                # Keep each subject's existing class where possible; new
                # subjects inherit the teacher's (single) current class.
                old_by_subject = {}
                fallback_class = None
                for assignment in user.teacher_assignments.select_related('subject', 'class_group'):
                    old_by_subject[assignment.subject_id] = assignment.class_group
                    if assignment.class_group_id and fallback_class is None:
                        fallback_class = assignment.class_group
                requested_ids = [s.pk for s in subjects]
                TeacherAssignment.objects.filter(teacher=user).exclude(subject_id__in=requested_ids).delete()
                for subject in subjects:
                    class_group = old_by_subject.get(subject.pk, fallback_class)
                    TeacherAssignment.objects.get_or_create(
                        teacher=user, subject=subject,
                        defaults={'class_group': class_group},
                    )
        elif req.change_class and req.requested_class_id:
            user.teacher_assignments.update(class_group=req.requested_class)
    req.status = ProfileChangeRequest.Status.APPROVED
    req.reviewed_by = reviewer
    req.reviewed_at = timezone.now()
    req.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'updated_at'])
    return True


@transaction.atomic
def reject_change_request(change_request, reviewer):
    req = ProfileChangeRequest.objects.select_for_update().get(pk=change_request.pk)
    if req.status != ProfileChangeRequest.Status.PENDING:
        return False
    req.status = ProfileChangeRequest.Status.REJECTED
    req.reviewed_by = reviewer
    req.reviewed_at = timezone.now()
    req.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'updated_at'])
    return True


def award_points(user, delta, reason, reference=''):
    """Add (or subtract) platform points and write the ledger entry."""
    from django.db.models import F
    from apps.accounts.models import PointsEvent
    if user is None or not delta:
        return None
    event = PointsEvent.objects.create(
        user=user, delta=int(delta), reason=reason, reference=str(reference)[:120])
    user.__class__.objects.filter(pk=user.pk).update(points=F('points') + int(delta))
    user.refresh_from_db(fields=['points'])
    if user.points < 0:
        user.__class__.objects.filter(pk=user.pk).update(points=0)
        user.points = 0
    return event


def user_rank(user, role=None):
    """1-based rank by points (0 if user has no points yet)."""
    if user is None or not getattr(user, 'points', 0):
        return 0
    from apps.accounts.models import User
    qs = User.objects.filter(points__gt=user.points, is_active=True)
    if role:
        qs = qs.filter(role=role)
    return qs.count() + 1


def strongest_subject(user):
    """Subject where the user performed best (by answer accuracy)."""
    from django.db.models import Count, Q
    from apps.exams.models import Answer
    row = (
        Answer.objects.filter(attempt__student=user, attempt__status__in=['submitted', 'auto_submitted'])
        .values('question__exam__subject__name')
        .annotate(total=Count('id'), correct=Count('id', filter=Q(is_correct=True)))
        .filter(total__gte=1)
        .order_by('-correct')
        .first()
    )
    if not row or not row['correct']:
        return None
    return {'name': row['question__exam__subject__name'], 'correct': row['correct'], 'total': row['total']}
