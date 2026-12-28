from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.models import Exam
from apps.schools.models import AcademicYear, ClassGroup, School, Subject
from apps.telegram_bot import client, services


class BotNewCommandsTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Bot Maktab', code='BOT-1')
        self.year = AcademicYear.objects.create(
            school=self.school, name='2026–2027', start_date='2026-09-01',
            end_date='2027-06-30', is_current=True)
        self.class_group = ClassGroup.objects.create(
            school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.subject = Subject.objects.create(school=self.school, name='Fizika')
        self.teacher = User.objects.create_user(
            username='bot_teacher', password='Test12345!', role='teacher',
            school=self.school, telegram_chat_id='501')
        self.root = User.objects.create_user(
            username='bot_root', password='Test12345!', role='superadmin',
            is_superuser=True, is_staff=True, telegram_chat_id='502')
        now = timezone.now()
        from apps.telegram_bot.models import TelegramBotSettings
        _st = TelegramBotSettings.get_solo()
        _st.require_backup = False
        _st.save(update_fields=['require_backup'])
        self.old_exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject,
            class_group=self.class_group, title='Bot eski imtihon',
            starts_at=now - timedelta(days=41), ends_at=now - timedelta(days=40),
            status=Exam.Status.LOCKED, duration_minutes=60, created_by=self.teacher)
        from apps.exams.models import Question
        Question.objects.create(exam=self.old_exam, text='Bot savoli?', kind='single', points=1)

    def test_imtihonlar_command(self):
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 501}, 'text': '/imtihonlar'})
        texts = [c.args[1] for c in send.call_args_list]
        self.assertTrue(any('Bot eski imtihon' in t for t in texts))

    def test_savollar_command_has_pdf_link(self):
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 501}, 'text': '/savollar'})
        texts = [c.args[1] for c in send.call_args_list]
        self.assertTrue(any('bank.pdf' in t for t in texts))
        self.assertTrue(any('PDF' in t for t in texts))

    def test_tozalash_denied_for_teacher(self):
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 501}, 'text': '/tozalash'})
        texts = [c.args[1] for c in send.call_args_list]
        self.assertTrue(any('faqat' in t for t in texts))
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())

    def test_tozalash_runs_for_superadmin(self):
        sent = []

        def recorder(chat_id, text, **kw):
            sent.append((str(chat_id), text))
            return True

        with patch.object(client, 'send_message', side_effect=recorder) as send:
            services.handle_message({'chat': {'id': 502}, 'text': '/tozalash'})
        # Stage 6: exam stays, questions deleted (results kept)
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(self.old_exam.questions.count(), 0)
        texts = [c.args[1] for c in send.call_args_list if len(c.args) > 1]
        self.assertTrue(any('Tozalash bajarildi' in t for t in texts))

    def test_help_lists_new_commands(self):
        self.assertIn('/imtihonlar', services.HELP_TEXT)
        self.assertIn('/savollar', services.HELP_TEXT)
        self.assertIn('/tozalash', services.HELP_TEXT)
