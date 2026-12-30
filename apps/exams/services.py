import random
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.db import transaction
from django.utils import timezone

from .models import Exam, ExamAttempt, Answer, ExamEvent


def attempt_deadline(attempt):
    duration_deadline = attempt.started_at + timedelta(minutes=attempt.exam.duration_minutes)
    return min(attempt.exam.ends_at, duration_deadline)


def get_or_create_attempt(exam, student, request=None):
    from apps.schools.models import Enrollment

    if student.role == 'student':
        enrolled = exam.class_group_id and exam.academic_year_id and Enrollment.objects.filter(
            student=student, class_group=exam.class_group,
            academic_year=exam.academic_year, is_active=True,
            class_group__school=exam.school, student__school=exam.school,
        ).exists()
        if not enrolled:
            return None, False
    with transaction.atomic():
        # Locking the exam row serializes attempt-number allocation on
        # PostgreSQL and prevents two simultaneous first attempts.
        locked_exam = Exam.objects.select_for_update().get(pk=exam.pk)
        attempts = locked_exam.attempts.filter(student=student).order_by('attempt_number')
        in_progress = attempts.filter(status=ExamAttempt.Status.IN_PROGRESS).first()
        if in_progress:
            return in_progress, False
        if attempts.count() >= locked_exam.max_attempts:
            return None, False
        attempt = ExamAttempt.objects.create(
            exam=locked_exam, student=student, attempt_number=attempts.count() + 1,
            max_score=sum(locked_exam.questions.values_list('points', flat=True)),
            ip_address=request.META.get('REMOTE_ADDR') if request else None,
            user_agent=request.META.get('HTTP_USER_AGENT', '')[:1000] if request else '',
        )
        return attempt, True


def _normalise_number(value):
    value = (value or '').strip().lower().replace(' ', '').replace(',', '.')
    try:
        number = float(value)
        if number == 0:
            return '0'
        return str(number).rstrip('0').rstrip('.')
    except (ValueError, TypeError):
        return value


def save_answers(attempt, post):
    """Validate and grade a submission, preserving unanswered questions."""
    exam = attempt.exam
    total = Decimal('0')
    max_score = Decimal('0')
    for question in exam.questions.prefetch_related('options'):
        max_score += Decimal(question.points)
        selected_ids = post.getlist(f'question_{question.id}')
        # Ignore malformed option ids instead of allowing a 500 error.
        valid_ids = []
        for value in selected_ids:
            try:
                valid_ids.append(int(value))
            except (TypeError, ValueError):
                continue
        selected = list(question.options.filter(id__in=valid_ids))
        numeric = post.get(f'question_{question.id}_numeric', '')
        essay = post.get(f'question_{question.id}_essay', '')
        if question.kind == 'numeric':
            correct = bool(numeric.strip()) and _normalise_number(question.correct_numeric_answer) == _normalise_number(numeric)
        elif question.kind == 'essay':
            # Essays are kept for teacher review and do not receive automatic points.
            correct = False
        else:
            correct_ids = set(question.options.filter(is_correct=True).values_list('id', flat=True))
            correct = bool(valid_ids) and set(valid_ids) == correct_ids
        answer, _ = Answer.objects.update_or_create(
            attempt=attempt, question=question,
            defaults={'numeric_answer': numeric or essay, 'is_correct': correct, 'points_awarded': Decimal(question.points) if correct else Decimal('0')},
        )
        answer.selected_options.set(selected)
        if correct:
            total += Decimal(question.points)
    attempt.max_score = int(max_score)
    attempt.score = total
    attempt.save(update_fields=['max_score', 'score'])
    return attempt


def finish_attempt(attempt, post=None, automatic=False):
    # A repeated POST or timer callback must not create a second submission or
    # change an already recorded result.
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        return attempt
    # On timeout, already saved answers are graded again without erasing them.
    if post is not None:
        save_answers(attempt, post)
    else:
        save_answers_from_existing(attempt)
    attempt.status = ExamAttempt.Status.AUTO_SUBMITTED if automatic else ExamAttempt.Status.SUBMITTED
    attempt.submitted_at = timezone.now()
    attempt.save(update_fields=['status', 'submitted_at', 'score', 'max_score'])
    ExamEvent.objects.create(attempt=attempt, event_type=ExamEvent.EventType.AUTO_SUBMIT if automatic else ExamEvent.EventType.SUBMIT)
    # Platform rating points: +2 for every correct answer.
    try:
        from apps.accounts.services import award_points
        correct_count = attempt.answers.filter(is_correct=True).count()
        if correct_count:
            award_points(attempt.student, correct_count * 2, 'exam', reference=f'attempt:{attempt.pk}')
    except Exception:
        pass
    return attempt


def save_answers_from_existing(attempt):
    """Recalculate points from saved Answer rows (used by automatic submit)."""
    total = Decimal('0')
    max_score = Decimal('0')
    for question in attempt.exam.questions.all():
        max_score += Decimal(question.points)
        answer = attempt.answers.filter(question=question).first()
        if answer and answer.is_correct and question.kind != 'essay':
            total += Decimal(question.points)
        if answer:
            answer.points_awarded = Decimal(question.points) if answer.is_correct and question.kind != 'essay' else Decimal('0')
            answer.save(update_fields=['points_awarded'])
    attempt.score = total
    attempt.max_score = int(max_score)


def ordered_questions(attempt):
    questions = list(attempt.exam.questions.prefetch_related('options'))
    if attempt.exam.shuffle_questions:
        random.Random(attempt.id * 101).shuffle(questions)
    return questions


def ordered_options(attempt, question):
    options = list(question.options.all())
    if attempt.exam.shuffle_options:
        random.Random(attempt.id * 1009 + question.id).shuffle(options)
    return options


def check_deadline(attempt):
    if attempt.status == ExamAttempt.Status.IN_PROGRESS and timezone.now() >= attempt_deadline(attempt):
        return finish_attempt(attempt, None, automatic=True)
    return attempt
