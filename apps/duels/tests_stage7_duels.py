"""Stage 7 tests: 1v1 challenges, toasts payload, quiz grading, finish flow."""
import json
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.duels.models import DuelChallenge, DuelMatch
from apps.exams.models import Exam, Question, QuestionOption, QuizSession
from apps.schools.models import AcademicYear, ClassGroup, Enrollment, School, Subject
from apps.billing.features import grant_tariff



class DuelChallengeTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Duel School')
        grant_tariff(self.school, 'premium')
        self.year = AcademicYear.objects.create(school=self.school, name='2026-2027',
                                                start_date=self._date(2026, 9, 1), end_date=self._date(2027, 5, 31), is_current=True)
        self.subject = Subject.objects.create(name='Matematika')
        self.cls = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='7-A', grade=7)
        self.alice = User.objects.create_user(username='alice', first_name='Alice', role='student', school=self.school)
        self.bob = User.objects.create_user(username='bob', first_name='Bob', role='student', school=self.school)
        for student in (self.alice, self.bob):
            Enrollment.objects.create(student=student, class_group=self.cls, academic_year=self.year, is_active=True)
        # bank exam with 2 questions (1 single + 1 numeric)
        now = timezone.now()
        self.exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject, class_group=self.cls,
            title='Bank', status=Exam.Status.PUBLISHED,
            starts_at=now - timedelta(hours=1), ends_at=now + timedelta(days=30),
            duration_minutes=60, created_by=self.alice)
        q1 = Question.objects.create(exam=self.exam, text='2+2?', kind='single', points=1, order=1)
        QuestionOption.objects.create(question=q1, text='3', order=1)
        QuestionOption.objects.create(question=q1, text='4', is_correct=True, order=2)
        q2 = Question.objects.create(exam=self.exam, text='3*3?', kind='numeric', points=1, order=2,
                                     correct_numeric_answer='9')
        self.q1, self.q2 = q1, q2

    def _date(self, y, m, d):
        import datetime
        return datetime.date(y, m, d)

    def test_challenge_page_lists_classes(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse('duel_challenge'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('7-A', response.content.decode())

    def test_class_students_api(self):
        self.bob.last_seen_at = timezone.now()
        self.bob.save(update_fields=['last_seen_at'])
        self.client.force_login(self.alice)
        response = self.client.get(reverse('duel_class_students', args=[self.cls.pk]))
        data = json.loads(response.content)
        self.assertTrue(data['ok'])
        names = [s['username'] for s in data['students']]
        self.assertIn('bob', names)
        bob = [s for s in data['students'] if s['username'] == 'bob'][0]
        self.assertTrue(bob['online'])

    def test_create_and_accept_flow(self):
        self.client.force_login(self.alice)
        response = self.client.post(reverse('duel_challenge_create'), {
            'opponent_id': self.bob.pk, 'subject_id': self.subject.pk,
        })
        data = json.loads(response.content)
        self.assertTrue(data['ok'])
        ch = DuelChallenge.objects.get(pk=data['challenge_id'])
        # opponent polling sees the invite toast with actions
        self.client.force_login(self.bob)
        toasts = json.loads(self.client.get(reverse('duel_incoming')).content)['toasts']
        invite = [t for t in toasts if t['kind'] == 'invite' and t['id'] == ch.pk]
        self.assertTrue(invite)
        self.assertIn('accept', invite[0]['actions'])
        # accept -> match + sessions created, redirect to play
        resp = self.client.post(reverse('duel_challenge_respond', args=[ch.pk]),
                                {'action': 'accept'})
        data = json.loads(resp.content)
        self.assertTrue(data['ok'])
        self.assertIn('/quiz/', data['play_url'])
        ch.refresh_from_db()
        self.assertEqual(ch.status, DuelChallenge.Status.ACCEPTED)
        self.assertEqual(QuizSession.objects.filter(duel_match=ch.match).count(), 2)

    def test_decline_notifies_challenger(self):
        ch = DuelChallenge.objects.create(challenger=self.alice, opponent=self.bob, subject=self.subject)
        self.client.force_login(self.bob)
        self.client.post(reverse('duel_challenge_respond', args=[ch.pk]), {'action': 'decline'})
        self.client.force_login(self.alice)
        toasts = json.loads(self.client.get(reverse('duel_incoming')).content)['toasts']
        declined = [t for t in toasts if t['kind'] == 'declined' and t['id'] == ch.pk]
        self.assertTrue(declined)

    def test_later_schedules(self):
        ch = DuelChallenge.objects.create(challenger=self.alice, opponent=self.bob, subject=self.subject)
        self.client.force_login(self.bob)
        resp = self.client.post(reverse('duel_challenge_respond', args=[ch.pk]),
                                {'action': 'later', 'hours': 3})
        data = json.loads(resp.content)
        self.assertTrue(data['ok'])
        self.assertEqual(data['result'], 'scheduled')
        ch.refresh_from_db()
        self.assertEqual(ch.status, DuelChallenge.Status.SCHEDULED)
        self.assertGreater(ch.scheduled_for, timezone.now())
        # out of range rejected
        ch2 = DuelChallenge.objects.create(challenger=self.alice, opponent=self.bob, subject=self.subject)
        resp = self.client.post(reverse('duel_challenge_respond', args=[ch2.pk]),
                                {'action': 'later', 'hours': 99})
        self.assertEqual(resp.status_code, 400)

    def test_quiz_grading_and_duel_finish(self):
        ch = DuelChallenge.objects.create(challenger=self.alice, opponent=self.bob, subject=self.subject)
        match = DuelMatch.objects.create(subject=self.subject, question_ids=[self.q1.pk, self.q2.pk])
        ch.match = match
        ch.status = DuelChallenge.Status.ACCEPTED
        ch.save(update_fields=['match', 'status'])
        s_alice = QuizSession.objects.create(user=self.alice, subject=self.subject,
                                             purpose=QuizSession.Purpose.DUEL, duel_match=match,
                                             question_ids=[self.q1.pk, self.q2.pk], total=2)
        s_bob = QuizSession.objects.create(user=self.bob, subject=self.subject,
                                           purpose=QuizSession.Purpose.DUEL, duel_match=match,
                                           question_ids=[self.q1.pk, self.q2.pk], total=2)
        correct_opt = self.q1.options.get(is_correct=True)
        # Alice: both correct (+20 points)
        self.client.force_login(self.alice)
        response = self.client.post(reverse('quiz_play', args=[s_alice.pk]), {
            f'question_{self.q1.pk}': str(correct_opt.pk),
            f'question_{self.q2.pk}_numeric': '9',
        })
        self.assertRedirects(response, reverse('quiz_play', args=[s_alice.pk]))
        s_alice.refresh_from_db()
        self.assertEqual(s_alice.correct_count, 2)
        self.assertEqual(s_alice.points_awarded, 20)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.points, 20)
        # Bob: 1 correct; match finishes, Alice wins (+30 duel_win)
        self.client.force_login(self.bob)
        self.client.post(reverse('quiz_play', args=[s_bob.pk]), {
            f'question_{self.q1.pk}': str(correct_opt.pk),
            f'question_{self.q2.pk}_numeric': '8',
        })
        match.refresh_from_db()
        self.assertEqual(match.status, DuelMatch.Status.FINISHED)
        self.assertEqual(match.winner, self.alice)
        self.alice.refresh_from_db()
        self.assertEqual(self.alice.points, 50)
        ch.refresh_from_db()
        self.assertEqual(ch.status, DuelChallenge.Status.FINISHED)

    def test_teacher_test_grades_and_awards(self):
        teacher = User.objects.create_user(username='teach', first_name='Teach', role='teacher', school=self.school)
        self.client.force_login(teacher)
        response = self.client.post(reverse('teacher_test'), {'subject_id': self.subject.pk})
        self.assertEqual(response.status_code, 302)
        session = QuizSession.objects.filter(user=teacher).first()
        self.assertIsNotNone(session)
        self.assertEqual(session.total, 2)
        correct_opt = self.q1.options.get(is_correct=True)
        self.client.post(reverse('quiz_play', args=[session.pk]), {
            f'question_{self.q1.pk}': str(correct_opt.pk),
            f'question_{self.q2.pk}_numeric': '9',
        })
        session.refresh_from_db()
        self.assertEqual(session.correct_count, 2)
        teacher.refresh_from_db()
        self.assertEqual(teacher.points, 10)  # 2 x 5
