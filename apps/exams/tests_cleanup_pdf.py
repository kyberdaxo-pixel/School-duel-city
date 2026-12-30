from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.cleanup import old_exams_qs, run_monthly_cleanup
from apps.telegram_bot.models import TelegramBotSettings
from apps.exams.models import Exam, Question, QuestionOption
from apps.schools.models import AcademicYear, ClassGroup, School, Subject


class CleanupPdfBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Cleanup Maktab', code='CLN-1')
        from apps.billing.features import grant_tariff
        grant_tariff(self.school, 'premium')
        self.year = AcademicYear.objects.create(
            school=self.school, name='2026–2027', start_date='2026-09-01',
            end_date='2027-06-30', is_current=True)
        self.class_group = ClassGroup.objects.create(
            school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.subject = Subject.objects.create(school=self.school, name='Matematika')
        self.director = User.objects.create_user(
            username='cln_director', password='Test12345!', role='school_admin',
            school=self.school, telegram_chat_id='111')
        self.teacher = User.objects.create_user(
            username='cln_teacher', password='Test12345!', role='teacher',
            school=self.school, telegram_chat_id='222')
        self.root = User.objects.create_user(
            username='cln_root', password='Test12345!', role='superadmin',
            is_superuser=True, is_staff=True, telegram_chat_id='333')
        now = timezone.now()
        self.old_exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject,
            class_group=self.class_group, title='Eski imtihon',
            starts_at=now - timedelta(days=41), ends_at=now - timedelta(days=40),
            status=Exam.Status.LOCKED, duration_minutes=60, created_by=self.teacher)
        q = Question.objects.create(exam=self.old_exam, text='2+2?', kind='single', points=1)
        QuestionOption.objects.create(question=q, text='4', is_correct=True, order=1)
        QuestionOption.objects.create(question=q, text='5', is_correct=False, order=2)
        self.fresh_exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject,
            class_group=self.class_group, title='Yangi imtihon',
            starts_at=now - timedelta(hours=1), ends_at=now + timedelta(days=1),
            status=Exam.Status.PUBLISHED, duration_minutes=60, created_by=self.teacher)
        # Stage 5: backup gate is covered in telegram_bot.tests_backup;
        # these tests exercise the reminder+delete flow with backup off.
        st = TelegramBotSettings.get_solo()
        st.require_backup = False
        st.save(update_fields=['require_backup'])


class CleanupTests(CleanupPdfBase):
    def test_old_exams_qs_only_old(self):
        ids = list(old_exams_qs().values_list('pk', flat=True))
        self.assertEqual(ids, [self.old_exam.pk])

    def test_cleanup_reminds_and_deletes(self):
        sent = []

        def recorder(chat_id, text, **kw):
            sent.append((str(chat_id), text))
            return True

        from apps.telegram_bot import client as tg_client_module
        with patch.object(tg_client_module, 'send_message', side_effect=recorder):
            stats = run_monthly_cleanup(send_reminders=True)
        self.assertTrue(stats['deleted'])
        self.assertEqual(stats['exams'], 1)
        self.assertEqual(stats['questions'], 1)
        # superadmin + director + teacher all reminded
        self.assertEqual({c for c, _ in sent}, {'111', '222', '333'})
        for _chat, text in sent:
            self.assertIn('PDF', text)
        # Stage 6: exam + results stay, only questions are deleted
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertTrue(Exam.objects.filter(pk=self.fresh_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 0)
        self.assertEqual(Question.objects.filter(exam_id=self.fresh_exam.pk).count(), 0)

    def test_cleanup_no_old_exams(self):
        Exam.objects.filter(pk=self.old_exam.pk).delete()
        stats = run_monthly_cleanup(send_reminders=False)
        self.assertFalse(stats['deleted'])
        self.assertTrue(Exam.objects.filter(pk=self.fresh_exam.pk).exists())


class BankPdfTests(CleanupPdfBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)

    def test_bank_pdf_download(self):
        response = self.client.get('/exams/bank.pdf/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_bank_pdf_older_only(self):
        response = self.client.get('/exams/bank.pdf/?older=1')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_single_exam_pdf(self):
        response = self.client.get(f'/exams/{self.old_exam.pk}/questions.pdf/')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_cleanup_view_superadmin_only(self):
        response = self.client.post('/exams/cleanup/')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.client.force_login(self.root)
        response = self.client.post('/exams/cleanup/')
        self.assertEqual(response.status_code, 302)
        # exam stays (results kept), its questions are gone
        self.assertTrue(Exam.objects.filter(pk=self.old_exam.pk).exists())
        self.assertEqual(Question.objects.filter(exam_id=self.old_exam.pk).count(), 0)
