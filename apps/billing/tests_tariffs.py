"""Stage 8 tests: tariff feature gating across roles."""
import datetime
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.features import (
    grant_tariff, school_has_feature, school_plan, user_has_feature,
)
from apps.exams.models import Exam, ExamAttempt, Question
from apps.schools.models import (
    AcademicYear, ClassGroup, Enrollment, School, Subject, TeacherAssignment,
)


def make_school(name, plan=None):
    """plan=None -> legacy school without subscription (falls back to base)."""
    school = School.objects.create(name=name, code=name[:3].upper())
    if plan:
        grant_tariff(school, plan)
    return school


class TariffTestBase(TestCase):
    def setUp(self):
        self.year_date = (datetime.date(2026, 9, 1), datetime.date(2027, 5, 31))

    def _school_with_users(self, name, plan):
        school = make_school(name, plan)
        year = AcademicYear.objects.create(
            school=school, name='2026-2027', start_date=self.year_date[0],
            end_date=self.year_date[1], is_current=True)
        subject = Subject.objects.create(name=f'{name} Matematika')
        cls = ClassGroup.objects.create(school=school, academic_year=year, name='7-A', grade=7)
        teacher = User.objects.create_user(username=f't_{name}', first_name='T', role='teacher', school=school)
        student = User.objects.create_user(username=f's_{name}', first_name='S', role='student', school=school)
        Enrollment.objects.create(student=student, class_group=cls, academic_year=year, is_active=True)
        return school, year, subject, cls, teacher, student

    def _bank_exam(self, school, year, subject, cls, teacher):
        now = timezone.now()
        exam = Exam.objects.create(
            school=school, academic_year=year, subject=subject, class_group=cls,
            title='Bank', status=Exam.Status.PUBLISHED, duration_minutes=60,
            starts_at=now - timezone.timedelta(hours=1) if hasattr(timezone, 'timedelta') else now,
            ends_at=now + timezone.timedelta(days=30) if hasattr(timezone, 'timedelta') else now,
            created_by=teacher)
        q = Question.objects.create(exam=exam, text='2+2?', kind='numeric', points=1, order=1,
                                    correct_numeric_answer='4')
        return exam, q


class RegistryTests(TariffTestBase):
    def test_plan_fallback_base_without_subscription(self):
        school = School.objects.create(name='Legacy', code='LEG')
        self.assertEqual(school.tariff, 'pilot_free')  # field default
        self.assertEqual(school_plan(school), 'base')  # no subscription -> base

    def test_tariff_respected_with_subscription(self):
        school = make_school('Pilotsch', 'pilot_free')
        self.assertEqual(school_plan(school), 'pilot_free')
        self.assertFalse(school_has_feature(school, 'top_users'))
        self.assertFalse(school_has_feature(school, 'duel_1v1'))

    def test_cumulative_features(self):
        base = make_school('BaseSch', 'base')
        self.assertTrue(school_has_feature(base, 'top_users'))
        self.assertTrue(school_has_feature(base, 'teacher_test'))
        self.assertTrue(school_has_feature(base, 'excel_import'))
        self.assertFalse(school_has_feature(base, 'duel_1v1'))
        self.assertFalse(school_has_feature(base, 'certificates'))
        self.assertFalse(school_has_feature(base, 'awards_layer'))

        premium = make_school('PremSch', 'premium')
        self.assertTrue(school_has_feature(premium, 'duel_1v1'))
        self.assertTrue(school_has_feature(premium, 'certificates'))
        self.assertTrue(school_has_feature(premium, 'two_factor'))
        self.assertFalse(school_has_feature(premium, 'awards_layer'))

        unlimited = make_school('UnlimSch', 'unlimited')
        self.assertTrue(school_has_feature(unlimited, 'awards_layer'))
        self.assertTrue(school_has_feature(unlimited, 'duel_1v1'))

    def test_superadmin_bypasses(self):
        admin = User.objects.create_superuser(username='boss8', first_name='B')
        self.assertTrue(user_has_feature(admin, 'duel_1v1'))
        self.assertTrue(user_has_feature(admin, 'awards_layer'))


class PilotGateTests(TariffTestBase):
    def setUp(self):
        super().setUp()
        (self.school, self.year, self.subject, self.cls,
         self.teacher, self.student) = self._school_with_users('PilotSch', 'pilot_free')

    def test_teacher_test_blocked(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('teacher_test'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('dashboard', response.url)

    def test_top_users_and_announcements_blocked(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('top_users')).status_code, 302)
        self.assertEqual(self.client.get(reverse('announcements')).status_code, 302)

    def test_duel_challenge_blocked(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse('duel_challenge'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('dashboard', response.url)

    def test_exam_import_blocked(self):
        from openpyxl import Workbook
        exam, _q = self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        wb = Workbook()
        ws = wb.active
        ws.append(['Savol', 'Turi', 'Ball', 'Variantlar', 'To‘g‘ri', 'Izoh'])
        ws.append(['3+3?', 'Raqam / formula', 1, '', '6', ''])
        buffer = BytesIO(); wb.save(buffer); buffer.seek(0)
        before = Question.objects.filter(exam=exam).count()
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('exam_import'), {
            'exam_id': exam.pk, 'file': (buffer, 'x.xlsx')})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Question.objects.filter(exam=exam).count(), before)

    def test_attempt_detail_blocked_for_student(self):
        exam, question = self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        attempt = ExamAttempt.objects.create(
            exam=exam, student=self.student, status='submitted', score=1, max_score=1,
            submitted_at=timezone.now())
        self.client.force_login(self.student)
        response = self.client.get(reverse('my_attempt_detail', args=[attempt.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn('dashboard', response.url)

    def test_bot_notify_blocked(self):
        from apps.telegram_bot import services as bot_services
        self.student.telegram_chat_id = '999'
        self.student.save(update_fields=['telegram_chat_id'])
        with patch('apps.telegram_bot.client.send_message', return_value=True) as mock:
            sent = bot_services.notify_user(self.student, 'salom')
        self.assertFalse(sent)
        mock.assert_not_called()


class BaseGateTests(TariffTestBase):
    def setUp(self):
        super().setUp()
        (self.school, self.year, self.subject, self.cls,
         self.teacher, self.student) = self._school_with_users('BaseSch2', 'base')

    def test_teacher_test_and_top_users_allowed(self):
        self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('teacher_test')).status_code, 200)
        self.assertEqual(self.client.get(reverse('top_users')).status_code, 200)
        self.assertEqual(self.client.get(reverse('announcements')).status_code, 200)

    def test_duel_and_certificates_blocked(self):
        exam, _q = self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        attempt = ExamAttempt.objects.create(
            exam=exam, student=self.student, status='submitted', score=9, max_score=10,
            submitted_at=timezone.now())
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('duel_challenge')).status_code, 302)
        response = self.client.post(reverse('certificate_issue'), {'attempt_id': attempt.pk})
        self.assertEqual(response.status_code, 302)
        from apps.exams.models import Certificate
        self.assertFalse(Certificate.objects.exists())

    def test_attempt_detail_allowed(self):
        exam, _q = self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        attempt = ExamAttempt.objects.create(
            exam=exam, student=self.student, status='submitted', score=1, max_score=1,
            submitted_at=timezone.now())
        self.client.force_login(self.student)
        response = self.client.get(reverse('my_attempt_detail', args=[attempt.pk]))
        self.assertEqual(response.status_code, 200)


class PremiumGateTests(TariffTestBase):
    def setUp(self):
        super().setUp()
        (self.school, self.year, self.subject, self.cls,
         self.teacher, self.student) = self._school_with_users('PremSch2', 'premium')

    def test_duel_challenge_allowed(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('duel_challenge')).status_code, 200)

    def test_certificate_allowed(self):
        exam, _q = self._bank_exam(self.school, self.year, self.subject, self.cls, self.teacher)
        attempt = ExamAttempt.objects.create(
            exam=exam, student=self.student, status='submitted', score=9, max_score=10,
            submitted_at=timezone.now())
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('certificate_issue'), {'attempt_id': attempt.pk})
        self.assertEqual(response.status_code, 200)
        from apps.exams.models import Certificate
        self.assertTrue(Certificate.objects.exists())

    def test_awards_layer_emoji_hidden(self):
        from apps.accounts.services import award_points
        award_points(self.student, 100, 'exam')
        self.client.force_login(self.student)
        response = self.client.get(reverse('top_users'))
        me = [u for u in response.context['users'] if u.pk == self.student.pk][0]
        self.assertEqual(me.rank_emoji, '')
        self.assertNotIn('👑', response.content.decode())


class UnlimitedAwardsTests(TariffTestBase):
    def test_emoji_visible_for_unlimited(self):
        from apps.accounts.services import award_points
        _s, _y, _sub, _cls, _t, top_student = self._school_with_users('UnlimTop', 'unlimited')
        _s2, _y2, _sub2, _cls2, _t2, premium_student = self._school_with_users('PremLow', 'premium')
        award_points(top_student, 500, 'exam')
        award_points(premium_student, 100, 'exam')
        self.client.force_login(premium_student)
        response = self.client.get(reverse('top_users'))
        users = {u.pk: u for u in response.context['users']}
        self.assertEqual(users[top_student.pk].rank_emoji, '👑')
        self.assertEqual(users[premium_student.pk].rank_emoji, '')
