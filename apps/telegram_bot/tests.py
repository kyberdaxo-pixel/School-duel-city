from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.accounts.models import User
from apps.schools.models import AcademicYear, ClassGroup, School
from apps.telegram_bot import client, services
from apps.telegram_bot.charts import bar_chart_png


class TelegramChartTests(TestCase):
    def test_bar_chart_png_is_png(self):
        png = bar_chart_png('Test', [('A', 10), ('B', 40)], suffix='%')
        self.assertTrue(png.startswith(b'\x89PNG'))

    def test_empty_chart_still_png(self):
        png = bar_chart_png('Bo‘sh', [])
        self.assertTrue(png.startswith(b'\x89PNG'))


@override_settings(TELEGRAM_ENABLED=True, TELEGRAM_BOT_TOKEN='fake-token',
                   TELEGRAM_ADMIN_CHAT_ID='100', TELEGRAM_DIRECTOR_CHAT_ID='200',
                   TELEGRAM_TEACHER_CHAT_ID='300', TELEGRAM_STUDENT_CHAT_ID='400')
class TelegramServiceTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='TG school', code='TG1')
        self.director = User.objects.create_user(
            username='tg_director', password='Test12345!', role='school_admin',
            school=self.school, telegram_chat_id='999')
        self.student = User.objects.create_user(
            username='tg_student', password='Test12345!', role='student', school=self.school)

    def test_personal_chat_id_wins_over_role_fallback(self):
        self.assertEqual(services.resolve_chat_id(self.director), '999')
        self.assertEqual(services.resolve_chat_id(self.student), '400')
        self.assertEqual(services.resolve_chat_id(role='superadmin'), '100')

    def test_admin_scan_sends_photo(self):
        with patch.object(client, 'send_photo', return_value=True) as photo, \
             patch.object(client, 'send_message', return_value=True):
            self.assertTrue(services.send_admin_scan())
            self.assertEqual(photo.call_args.args[0], '100')
            self.assertTrue(photo.call_args.args[1].startswith(b'\x89PNG'))
            text = services.admin_scan_text()
            self.assertIn('platforma skaneri', text.lower())

    def test_unknown_chat_gets_instructions(self):
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 777}, 'text': '/start'})
            self.assertEqual(send.call_args.args[0], 777)
            self.assertIn('777', send.call_args.args[1])

    def test_student_natija_command(self):
        self.student.telegram_chat_id = '888'
        self.student.save(update_fields=['telegram_chat_id'])
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 888}, 'text': '/natija'})
            self.assertIn(888, [c.args[0] for c in send.call_args_list])


@override_settings(TELEGRAM_ENABLED=False, TELEGRAM_BOT_TOKEN='')
class TelegramDisabledTests(TestCase):
    def test_disabled_client_is_noop(self):
        self.assertFalse(client.bot_enabled())
        self.assertFalse(client.send_message('1', 'hello'))
        self.assertEqual(client.get_updates(), ([], None))
