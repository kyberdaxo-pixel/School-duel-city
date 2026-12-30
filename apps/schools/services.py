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


def teacher_classes(teacher):
    """Distinct classes a teacher is assigned to (same school only)."""
    if not teacher or teacher.role != 'teacher':
        return ClassGroup.objects.none()
    return ClassGroup.objects.filter(
        teacher_assignments__teacher=teacher,
        school=teacher.school,
        is_archived=False,
    ).distinct().select_related('academic_year')


def class_students(class_group):
    from apps.schools.models import Enrollment
    return Enrollment.objects.filter(
        class_group=class_group, is_active=True,
        student__school=class_group.school,
    ).select_related('student').order_by('student__last_name', 'student__first_name')


def student_attempt_breakdown(attempt):
    """Per-question detail: where exactly the student made mistakes."""
    rows = []
    answers = {a.question_id: a for a in attempt.answers.prefetch_related('selected_options')}
    for question in attempt.exam.questions.prefetch_related('options').order_by('order', 'id'):
        options = list(question.options.all())
        correct_options = [o for o in options if o.is_correct]
        answer = answers.get(question.pk)
        selected = list(answer.selected_options.all()) if answer else []
        if question.kind == 'numeric':
            student_answer = answer.numeric_answer if answer and answer.numeric_answer else '—'
            correct_answer = question.correct_numeric_answer or '—'
        elif question.kind == 'essay':
            student_answer = answer.numeric_answer if answer and answer.numeric_answer else '—'
            correct_answer = 'Tekshiruv talab qiladi'
        else:
            student_answer = ', '.join(o.text for o in selected) or 'Javob berilmagan'
            correct_answer = ', '.join(o.text for o in correct_options) or '—'
        rows.append({
            'question': question,
            'student_answer': student_answer,
            'correct_answer': correct_answer,
            'is_correct': bool(answer and answer.is_correct),
            'points_awarded': answer.points_awarded if answer else 0,
            'points': question.points,
        })
    return rows


def class_report_data(class_group, subject=None):
    """Per-student averages for a class report (with diagram data)."""
    enrollments = class_students(class_group)
    attempts_qs = ExamAttempt.objects.filter(
        exam__class_group=class_group, exam__school=class_group.school,
        student__school=class_group.school,
        status__in=['submitted', 'auto_submitted'],
    )
    if subject is not None:
        attempts_qs = attempts_qs.filter(exam__subject=subject)
    rows = []
    for enrollment in enrollments:
        student_attempts = attempts_qs.filter(student=enrollment.student)
        percents = [a.percentage for a in student_attempts]
        rows.append({
            'student': enrollment.student,
            'attempts': student_attempts.count(),
            'average': round(sum(percents) / len(percents), 1) if percents else 0,
            'best': max(percents) if percents else 0,
            'last': percents[0] if percents else 0,
        })
    return rows


def parse_student_rows(uploaded):
    """Parse XLSX/CSV rows of students. Returns (rows, errors)."""
    import csv
    import io
    errors = []
    rows = []
    try:
        if uploaded.name.lower().endswith('.xlsx'):
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(uploaded.read()), read_only=True, data_only=True)
            raw = list(workbook.active.iter_rows(values_only=True))
            if not raw:
                return [], ['Fayl bo‘sh.']
            headers = [str(v or '').strip().lower() for v in raw[0]]
            data = [dict(zip(headers, row)) for row in raw[1:]]
        else:
            text = uploaded.read().decode('utf-8-sig')
            reader = csv.DictReader(io.StringIO(text))
            data = [{str(k or '').strip().lower(): v for k, v in row.items()} for row in reader]
    except Exception as exc:  # malformed file
        return [], [f'Faylni o‘qib bo‘lmadi: {exc}']
    aliases = {
        'first_name': ('first_name', 'ism', 'firstname', 'name', 'nom'),
        'last_name': ('last_name', 'familiya', 'lastname', 'family'),
        'username': ('username', 'login', 'foydalanuvchi'),
        'email': ('email', 'e-mail', 'pochta'),
    }
    for index, row in enumerate(data, start=2):
        def pick(field):
            for key in aliases[field]:
                value = row.get(key)
                if value not in (None, ''):
                    return str(value).strip()
            return ''
        first = pick('first_name')
        if not first:
            errors.append(f'{index}-qatorda ism bo‘sh.')
            continue
        rows.append({
            'first_name': first, 'last_name': pick('last_name'),
            'username': pick('username'), 'email': pick('email'),
        })
    return rows, errors


def class_weak_topics(class_group, limit=5):
    """Weakest question topics for a class (by answer accuracy)."""
    from django.db.models import Count, Q
    from apps.exams.models import Answer
    student_ids = class_group.enrollments.filter(is_active=True).values_list('student_id', flat=True)
    rows = (
        Answer.objects.filter(attempt__student_id__in=student_ids,
                              attempt__status__in=['submitted', 'auto_submitted'])
        .values('question__text', 'question__exam__subject__name')
        .annotate(total=Count('id'), correct=Count('id', filter=Q(is_correct=True)))
        .filter(total__gte=3)
        .order_by('correct', '-total')[:limit * 2]
    )
    result = []
    for row in rows:
        if row['total'] and row['correct'] * 100 / row['total'] < 70:
            result.append({
                'subject': row['question__exam__subject__name'],
                'question': (row['question__text'] or '')[:120],
                'correct': row['correct'], 'total': row['total'],
                'percent': round(row['correct'] * 100 / row['total'], 1),
            })
        if len(result) >= limit:
            break
    return result
