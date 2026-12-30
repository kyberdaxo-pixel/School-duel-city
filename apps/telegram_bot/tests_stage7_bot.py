"""Stage 7 tests: bot reminders (exam/subscription), weekly digest, broadcast."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.schools.models import ParentLink as ParentStudent, School
from apps.telegram_bot import services as bot_services
from apps.telegram_bot.models import TelegramBotSettings


class Stage7BotTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Bot School')
        self.student = User.objects.create_user(username='bstud', first_name='B', role='student', school=self.school)
        self.student.telegram_chat_id = '111'
        self.student.save(update_fields=['telegram_chat_id'])
        patcher = patch('apps.telegram_bot.client.send_message', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exam_reminder_sent_once(self):
        import datetime
        from apps.exams.models import Exam
        from apps.schools.models import AcademicYear, ClassGroup, Enrollment, Subject
        year = AcademicYear.objects.create(school=self.school, name='2026-2027',
                                           start_date=datetime.date(2026, 9, 1),
                                           end_date=datetime.date(2027, 5, 31), is_current=True)
        subject = Subject.objects.create(name='Fizika')
        cls = ClassGroup.objects.create(school=self.school, academic_year=year, name='9-A', grade=9)
        Enrollment.objects.create(student=self.student, class_group=cls, academic_year=year, is_active=True)
        now = timezone.now()
        Exam.objects.create(school=self.school, academic_year=year, subject=subject, class_group=cls,
                            title='Fizika', status=Exam.Status.PUBLISHED,
                            starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=3),
                            duration_minutes=60, created_by=self.student)
        first = bot_services.send_exam_reminders()
        self.assertGreaterEqual(first, 1)
        second = bot_services.send_exam_reminders()
        self.assertEqual(second, 0)

    def test_announcement_broadcast(self):
        from apps.core.models import Announcement
        ann = Announcement.objects.create(title='Salom', body='Dunyo', created_by=self.student)
        sent = bot_services.broadcast_announcement(ann)
        self.assertGreaterEqual(sent, 1)

    def test_parent_digest_monday_gate(self):
        parent = User.objects.create_user(username='parent1', first_name='Mom', role='parent', school=self.school)
        parent.telegram_chat_id = '222'
        parent.save(update_fields=['telegram_chat_id'])
        ParentStudent.objects.create(parent=parent, student=self.student)
        # On a non-Monday it must skip quietly (no crash either way).
        result = bot_services.send_weekly_parent_digest()
        self.assertIsInstance(result, int)
        TelegramBotSettings.get_solo()  # still usable

    def test_weekly_top10_no_crash(self):
        result = bot_services.send_weekly_top10()
        self.assertIsInstance(result, int)
