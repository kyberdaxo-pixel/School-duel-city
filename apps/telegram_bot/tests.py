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

    def test_unknown_chat_begins_login_flow(self):
        from apps.telegram_bot.models import TelegramLoginStep
        with patch.object(client, 'send_message') as send:
            services.handle_message({'chat': {'id': 777}, 'text': '/start'})
            self.assertEqual(send.call_args.args[0], 777)
            self.assertIn('login', send.call_args.args[1].lower())
        step = TelegramLoginStep.objects.get(chat_id='777')
        self.assertEqual(step.step, TelegramLoginStep.STEP_LOGIN)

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


def _callback(chat_id, data, message_id=42, qid='q1'):
    return {'callback_query': {
        'id': qid, 'data': data, 'from': {'id': chat_id},
        'message': {'message_id': message_id, 'chat': {'id': chat_id}},
    }}


def _all_callback_data(send_mock):
    values = set()
    for call in send_mock.call_args_list:
        markup = call.kwargs.get('reply_markup') or {}
        for row in markup.get('inline_keyboard', []):
            for button in row:
                values.add(button.get('callback_data'))
    return values


@override_settings(TELEGRAM_ENABLED=True, TELEGRAM_BOT_TOKEN='fake-token',
                   TELEGRAM_ADMIN_CHAT_ID='100')
class TelegramLoginFlowTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Login school', code='LG1')
        self.boss = User.objects.create_user(
            username='boss', password='Boss12345!', role='superadmin',
            is_superuser=True, is_staff=True, first_name='Big', last_name='Boss')
        self.teacher = User.objects.create_user(
            username='tg_teacher', password='Teach12345!', role='teacher', school=self.school)

    def _login(self, chat_id, username, password):
        services.handle_message({'chat': {'id': chat_id}, 'text': '/start'})
        services.handle_message({'chat': {'id': chat_id}, 'text': username})
        services.handle_message({'chat': {'id': chat_id}, 'text': password,
                                 'from': {'username': 'boss_tg'}})

    def test_full_login_links_chat_and_shows_superadmin_menu(self):
        with patch.object(client, 'send_message', return_value=True) as send:
            self._login(555, 'boss', 'Boss12345!')
        self.boss.refresh_from_db()
        self.assertEqual(self.boss.telegram_chat_id, '555')
        self.assertEqual(self.boss.telegram_username, 'boss_tg')
        self.assertIn('report:admin', _all_callback_data(send))
        self.assertIn('settings:open', _all_callback_data(send))

    def test_wrong_password_rejected_and_step_resets(self):
        from apps.telegram_bot.models import TelegramLoginStep
        with patch.object(client, 'send_message', return_value=True):
            self._login(556, 'boss', 'WrongPass123!')
        self.boss.refresh_from_db()
        self.assertEqual(self.boss.telegram_chat_id, '')
        step = TelegramLoginStep.objects.get(chat_id='556')
        self.assertEqual(step.step, TelegramLoginStep.STEP_LOGIN)
        self.assertEqual(step.attempts, 1)

    def test_three_wrong_attempts_abort_login(self):
        from apps.telegram_bot.models import TelegramLoginStep
        with patch.object(client, 'send_message', return_value=True):
            services.handle_message({'chat': {'id': 557}, 'text': '/start'})
            for _ in range(3):
                services.handle_message({'chat': {'id': 557}, 'text': 'boss'})
                services.handle_message({'chat': {'id': 557}, 'text': 'WrongPass123!'})
        self.assertFalse(TelegramLoginStep.objects.filter(chat_id='557').exists())

    def test_teacher_login_menu_has_class_report(self):
        with patch.object(client, 'send_message', return_value=True) as send:
            self._login(558, 'tg_teacher', 'Teach12345!')
        self.assertIn('report:class', _all_callback_data(send))
        self.assertNotIn('settings:open', _all_callback_data(send))

    def test_settings_callback_changes_interval(self):
        from apps.telegram_bot.models import TelegramBotSettings
        self.boss.telegram_chat_id = '900'
        self.boss.save(update_fields=['telegram_chat_id'])
        with patch.object(client, 'answer_callback_query', return_value=True),              patch.object(client, 'edit_message_text', return_value=True),              patch.object(client, 'send_message', return_value=True):
            services.handle_callback_query(_callback(900, 'settings:interval:180'))
        self.assertEqual(TelegramBotSettings.get_solo().interval_minutes, 180)

    def test_settings_callback_denied_for_teacher(self):
        from apps.telegram_bot.models import TelegramBotSettings
        TelegramBotSettings.get_solo()
        self.teacher.telegram_chat_id = '901'
        self.teacher.save(update_fields=['telegram_chat_id'])
        with patch.object(client, 'answer_callback_query', return_value=True) as answer:
            services.handle_callback_query(_callback(901, 'settings:toggle'))
        self.assertTrue(TelegramBotSettings.get_solo().enabled)
        self.assertTrue(answer.call_args.kwargs.get('show_alert'))

    def test_admin_scan_gating_by_settings(self):
        from django.utils import timezone
        from apps.telegram_bot.models import TelegramBotSettings
        st = TelegramBotSettings.get_solo()
        with patch.object(client, 'send_photo', return_value=True) as photo:
            st.enabled = False
            st.save(update_fields=['enabled', 'updated_at'])
            self.assertFalse(services.send_admin_scan())
            self.assertFalse(photo.called)
            st.enabled = True
            st.last_scan_at = timezone.now()
            st.save(update_fields=['enabled', 'last_scan_at', 'updated_at'])
            self.assertFalse(services.send_admin_scan())
            self.assertTrue(services.send_admin_scan(force=True))
            self.assertTrue(photo.called)

    def test_logout_unlinks_chat(self):
        self.teacher.telegram_chat_id = '902'
        self.teacher.save(update_fields=['telegram_chat_id'])
        with patch.object(client, 'send_message', return_value=True):
            services.handle_message({'chat': {'id': 902}, 'text': '/logout'})
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.telegram_chat_id, '')
