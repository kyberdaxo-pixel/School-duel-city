"""Random-question quiz engine (1v1 duels + teacher tests)."""
import random

from django.utils import timezone

POINTS_PER_CORRECT = {'duel': 10, 'teacher_test': 5}
DEFAULT_COUNT = 10


def bank_questions(subject, school=None, schools=None):
    """Non-essay questions from the bank for a subject (optionally scoped)."""
    from apps.exams.models import Question
    qs = Question.objects.filter(exam__subject=subject).exclude(kind='essay')
    school_ids = set()
    if school is not None:
        school_ids.add(school.pk)
    for s in (schools or []):
        if s is not None:
            school_ids.add(s.pk)
    if school_ids:
        qs = qs.filter(exam__school_id__in=school_ids)
    return qs


def pick_questions(subject, school=None, schools=None, count=DEFAULT_COUNT):
    ids = list(bank_questions(subject, school=school, schools=schools).values_list('pk', flat=True))
    if not ids:
        return []
    random.shuffle(ids)
    return ids[:max(1, count)]


def create_quiz_session(user, subject, purpose, school=None, schools=None,
                        count=DEFAULT_COUNT, duel_match=None, question_ids=None):
    from apps.exams.models import QuizSession
    ids = question_ids if question_ids is not None else pick_questions(
        subject, school=school, schools=schools, count=count)
    session = QuizSession.objects.create(
        user=user, subject=subject, purpose=purpose, duel_match=duel_match,
        question_ids=list(ids), total=len(ids))
    return session


def _is_correct(question, selected_ids, numeric_value):
    if question.kind == 'numeric':
        from apps.exams.services import _normalise_number
        return bool(numeric_value.strip()) and _normalise_number(question.correct_numeric_answer) == _normalise_number(numeric_value)
    correct_ids = {o.pk for o in question.options.filter(is_correct=True)}
    return bool(selected_ids) and set(selected_ids) == correct_ids


def grade_quiz(session, post):
    """Grade a finished quiz POST; award platform points once."""
    from apps.accounts.services import award_points
    if session.status == session.Status.FINISHED:
        return session
    correct = 0
    questions = session.questions()
    for question in questions:
        selected = []
        for value in post.getlist(f'question_{question.pk}'):
            try:
                selected.append(int(value))
            except (TypeError, ValueError):
                continue
        numeric = post.get(f'question_{question.pk}_numeric', '')
        if _is_correct(question, selected, numeric):
            correct += 1
    per = POINTS_PER_CORRECT.get(session.purpose, 5)
    awarded = correct * per
    session.correct_count = correct
    session.points_awarded = awarded
    session.status = session.Status.FINISHED
    session.finished_at = timezone.now()
    session.save(update_fields=['correct_count', 'points_awarded', 'status', 'finished_at'])
    if awarded:
        reason = 'duel' if session.purpose == session.Purpose.DUEL else 'teacher_test'
        award_points(session.user, awarded, reason, reference=f'quiz:{session.pk}')
    return session
