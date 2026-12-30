from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.models import Exam, Question, QuestionOption
from apps.exams.backup import build_platform_backup_pdf, build_platform_backup_xlsx
from apps.exams.cleanup import run_monthly_cleanup
from apps.schools.models import AcademicYear, ClassGroup, School, Subject
from apps.telegram_bot import client, services
from apps.telegram_bot.models import BackupTargetStep, TelegramBackupTarget, TelegramBotSettings


def _callback(chat_id, data, message_id=9):
    return {'callback_query': {
        'id': 'cb1', 'data': data,
        'message': {'chat': {'id': chat_id}, 'message_id': message_id},
    }}


class BackupCleanupBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Backup Maktab', code='BCK-1')
        self.year = AcademicYear.objects.create(
            school=self.school, name='2026–2027', start_date='2026-09-01',
            end_date='2027-06-30', is_current=True)
        self.class_group = ClassGroup.objects.create(
            school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.subject = Subject.objects.create(school=self.school, name='Matematika')
        self.root = User.objects.create_user(
            username='bck_root', password='Test12345!', role='superadmin',
            is_superuser=True, is_staff=True, telegram_chat_id='502')
        self.teacher = User.objects.create_user(
            username='bck_teacher', password='Test12345!', role='teacher',
            school=self.school, telegram_chat_id='501')
        self.student = User.objects.create_user(
            username='bck_student', password='Test12345!', role='student',
            school=self.school, telegram_chat_id='503')
        now = timezone.now()
        self.old_exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject,
            class_group=self.class_group, title='Zaxira imtihon',
            starts_at=now - timedelta(days=41), ends_at=now - timedelta(days=40),
            status=Exam.Status.LOCKED, duration_minutes=60, created_by=self.teacher)
        q = Question.objects.create(exam=self.old_exam, text='3+3?', kind='single', points=1)
        QuestionOption.objects.create(question=q, text='6', is_correct=True, order=1)
        QuestionOption.objects.create(question=q, text='7', order=2)

    def recorder(self, store, result=True):
        def _record(chat_id, *args, **kwargs):
            text = args[0] if args else kwargs.get('text', '')
            store.append((str(chat_id), text, kwargs))
            return result
        return _record


class BackupBuilderTests(BackupCleanupBase):
    def test_pdf_and_xlsx_build(self):
        pdf = build_platform_backup_pdf()
        self.assertTrue(pdf.startswith(b'%PDF'))
        xlsx = build_platform_backup_xlsx()
        self.assertTrue(xlsx.startswith(b'PK'))


class BackupGateTests(BackupCleanupBase):
    def test_no_targets_aborts_and_reports(self):
        sent = []
        with patch.object(client, 'send_message', side_effect=self.recorder(sent)):
            stats = run_monthly_cleanup(send_reminders=True)
        self.assertTrue(stats['aborted'])
        self.assertEqual(stats['reason'], 'no_targets')
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 1)
        texts = [t for _c, t, _kw in sent]
        self.assertTrue(any('TO‘XTATILDI' in t for t in texts))
        self.assertTrue(any(c == '502' for c, _t, _kw in sent))

    def test_target_success_allows_deletion(self):
        TelegramBackupTarget.objects.create(chat_id='@zahirakanal', title='Zahira')
        sent, docs = [], []

        def doc_recorder(chat_id, data, filename, **kwargs):
            docs.append((str(chat_id), filename))
            return True

        with patch.object(client, 'send_message', side_effect=self.recorder(sent)), \
                patch.object(client, 'send_document', side_effect=doc_recorder):
            stats = run_monthly_cleanup(send_reminders=True)
        self.assertFalse(stats['aborted'])
        self.assertTrue(stats['deleted'])
        self.assertEqual(stats['backup_sent'], 1)
        self.assertEqual(len(docs), 2)
        self.assertTrue(all(c == '@zahirakanal' for c, _f in docs))
        # Stage 6: exam remains, questions deleted
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 0)

    def test_send_failure_aborts_deletion(self):
        TelegramBackupTarget.objects.create(chat_id='-100999', title='Guruh')
        sent = []
        with patch.object(client, 'send_message', side_effect=self.recorder(sent)), \
                patch.object(client, 'send_document', return_value=False):
            stats = run_monthly_cleanup(send_reminders=True)
        self.assertTrue(stats['aborted'])
        self.assertEqual(stats['reason'], 'send_failed')
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 1)

    def test_require_backup_off_allows_deletion(self):
        st = TelegramBotSettings.get_solo()
        st.require_backup = False
        st.save(update_fields=['require_backup'])
        sent = []
        with patch.object(client, 'send_message', side_effect=self.recorder(sent)):
            stats = run_monthly_cleanup(send_reminders=True)
        self.assertFalse(stats['aborted'])
        self.assertTrue(stats['deleted'])
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 0)


class BackupBotFlowTests(BackupCleanupBase):
    def test_add_target_via_callback_and_text(self):
        with patch.object(client, 'answer_callback_query', return_value=True), \
                patch.object(client, 'edit_message_text', return_value=True), \
                patch.object(client, 'send_message', return_value=True):
            services.handle_callback_query(_callback(502, 'backup:add'))
        self.assertTrue(BackupTargetStep.objects.filter(chat_id='502').exists())
        with patch.object(client, 'send_message', return_value=True), \
                patch.object(client, 'get_chat', return_value={'title': 'Mening kanalim'}):
            services.handle_message({'chat': {'id': 502}, 'text': '@zahirakanal'})
        target = TelegramBackupTarget.objects.get(chat_id='@zahirakanal')
        self.assertEqual(target.title, 'Mening kanalim')
        self.assertFalse(BackupTargetStep.objects.filter(chat_id='502').exists())

    def test_zaxira_add_command_and_delete_callback(self):
        with patch.object(client, 'send_message', return_value=True), \
                patch.object(client, 'get_chat', return_value={'title': 'Guruh nomi'}):
            services.handle_message({'chat': {'id': 502}, 'text': '/zaxira_add -1001234567890'})
        target = TelegramBackupTarget.objects.get(chat_id='-1001234567890')
        with patch.object(client, 'answer_callback_query', return_value=True), \
                patch.object(client, 'edit_message_text', return_value=True):
            services.handle_callback_query(_callback(502, f'backup:del:{target.pk}'))
        self.assertFalse(TelegramBackupTarget.objects.filter(pk=target.pk).exists())

    def test_teacher_cannot_add_target(self):
        with patch.object(client, 'send_message', return_value=True):
            services.handle_message({'chat': {'id': 501}, 'text': '/zaxira_add @kanal'})
        self.assertEqual(TelegramBackupTarget.objects.count(), 0)

    def test_backup_toggle_flips_setting(self):
        st = TelegramBotSettings.get_solo()
        self.assertTrue(st.require_backup)
        with patch.object(client, 'answer_callback_query', return_value=True), \
                patch.object(client, 'edit_message_text', return_value=True):
            services.handle_callback_query(_callback(502, 'settings:backup_toggle'))
        st.refresh_from_db()
        self.assertFalse(st.require_backup)

    def test_cleanup_result_text_aborted(self):
        text = services.cleanup_result_text({'aborted': True, 'reason': 'no_targets', 'exams': 3})
        self.assertIn('o‘chirilmaydi', text)
        self.assertIn('Zaxira kanallari', text)


from apps.audit.models import AuditLog
from apps.audit.services import append_audit, verify_chain
from apps.exams.models import ExamAttempt, ExamEvent


class ResultsKeptAndLogsCleanedTests(BackupCleanupBase):
    def test_questions_deleted_results_kept_logs_cleaned(self):
        st = TelegramBotSettings.get_solo()
        st.require_backup = False
        st.save(update_fields=['require_backup'])
        attempt = ExamAttempt.objects.create(
            exam=self.old_exam, student=self.student, max_score=1)
        attempt.score = 1
        attempt.save(update_fields=['score'])
        event = ExamEvent.objects.create(
            attempt=attempt, event_type=ExamEvent.EventType.TAB_SWITCH)
        ExamEvent.objects.filter(pk=event.pk).update(
            created_at=timezone.now() - timedelta(days=45))
        old_log = append_audit(actor=self.root, action='exam.deleted', description='eski')
        AuditLog.objects.filter(pk=old_log.pk).update(
            created_at=timezone.now() - timedelta(days=45))
        fresh_log = append_audit(actor=self.root, action='exam.created', description='yangi')

        with patch.object(client, 'send_message', return_value=True):
            stats = run_monthly_cleanup(send_reminders=False)

        self.assertTrue(stats['deleted'])
        self.assertEqual(stats['results_kept'], 1)
        self.assertGreaterEqual(stats['logs_cleaned'], 2)
        # questions gone, exam + attempt + score remain
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 0)
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        attempt.refresh_from_db()
        self.assertEqual(int(attempt.score), 1)
        # junk logs cleaned, fresh audit log kept, chain still verifies
        self.assertFalse(ExamEvent.objects.filter(pk=event.pk).exists())
        self.assertFalse(AuditLog.objects.filter(pk=old_log.pk).exists())
        self.assertTrue(AuditLog.objects.filter(pk=fresh_log.pk).exists())
        self.assertTrue(verify_chain())
        # second run: nothing left to clean (exam has no questions anymore)
        with patch.object(client, 'send_message', return_value=True):
            stats2 = run_monthly_cleanup(send_reminders=False)
        self.assertFalse(stats2['deleted'])
