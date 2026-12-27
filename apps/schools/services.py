from datetime import timedelta
from decimal import Decimal
from django.db.models import Avg, Count
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.models import Exam, ExamAttempt
from .models import ClassGroup


def school_stats(school=None):
    exams = Exam.objects.all()
    attempts = ExamAttempt.objects.all()
    students = User.objects.filter(role='student')
    classes = ClassGroup.objects.all()
    if school:
        exams = exams.filter(school=school)
        attempts = attempts.filter(exam__school=school)
        students = students.filter(school=school)
        classes = classes.filter(school=school)
    submitted = attempts.filter(status__in=['submitted', 'auto_submitted'])
    average = submitted.aggregate(value=Avg('score'))['value'] or 0
    return {
        'exams': exams.count(),
        'published_exams': exams.filter(status=Exam.Status.PUBLISHED).count(),
        'attempts': submitted.count(),
        'average_score': round(float(average), 1),
        'students': students.count(),
        'classes': classes.count(),
    }


def attendance_summary(school=None):
    exams = Exam.objects.filter(status__in=[Exam.Status.PUBLISHED, Exam.Status.LOCKED])
    if school:
        exams = exams.filter(school=school)
    values = []
    for exam in exams[:30]:
        from apps.core.services import attendance_for_exam
        values.append(attendance_for_exam(exam))
    if not values:
        return {'percent': Decimal('0'), 'applies': 0, 'total': 0}
    percent = sum((v['percent'] for v in values), Decimal('0')) / len(values)
    return {'percent': percent.quantize(Decimal('0.1')), 'applies': sum(1 for v in values if v['applies']), 'total': len(values)}


def exam_trend(school=None, days=7):
    attempts = ExamAttempt.objects.filter(status__in=['submitted', 'auto_submitted'])
    if school:
        attempts = attempts.filter(exam__school=school)
    since = timezone.now() - timedelta(days=days - 1)
    rows = attempts.filter(submitted_at__gte=since).values('submitted_at__date').annotate(total=Count('id'), average=Avg('score')).order_by('submitted_at__date')
    by_date = {row['submitted_at__date']: row for row in rows}
    result = []
    for offset in range(days):
        date = timezone.localdate() - timedelta(days=days - 1 - offset)
        row = by_date.get(date)
        result.append({'date': date, 'total': row['total'] if row else 0, 'average': round(float(row['average'] or 0), 1) if row else 0})
    return result
