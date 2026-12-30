"""Stage 7 tests: exam access code, import, auto-test, certificates."""
from datetime import timedelta
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.exams.models import Certificate, Exam, ExamAttempt, Question
from apps.schools.models import AcademicYear, ClassGroup, School, Subject
from apps.billing.features import grant_tariff



class Stage7ExamTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Exam School')
        grant_tariff(self.school, 'premium')
        import datetime
        self.year = AcademicYear.objects.create(school=self.school, name='2026-2027',
                                                start_date=datetime.date(2026, 9, 1),
                                                end_date=datetime.date(2027, 5, 31), is_current=True)
        self.subject = Subject.objects.create(name='Tarix')
        self.cls = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='8-B', grade=8)
        self.teacher = User.objects.create_user(username='t1', first_name='T', role='teacher', school=self.school)
        self.student = User.objects.create_user(username='s1', first_name='S', role='student', school=self.school)
        now = timezone.now()
        self.exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject, class_group=self.cls,
            title='Tarix testi', status=Exam.Status.PUBLISHED,
            starts_at=now - timedelta(hours=1), ends_at=now + timedelta(hours=5),
            duration_minutes=60, created_by=self.teacher)
        Question.objects.create(exam=self.exam, text='S1?', kind='single', points=1, order=1)

    def test_access_code_generated(self):
        self.assertEqual(len(self.exam.access_code), 6)
        self.assertTrue(self.exam.access_code.isalnum())

    def test_join_by_code_redirects_to_take(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse('exam_join'), {'access_code': self.exam.access_code.lower()})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.endswith(f'/exams/{self.exam.pk}/take/'))

    def test_join_wrong_code(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse('exam_join'), {'access_code': 'XXXXXX'})
        self.assertRedirects(response, reverse('exams'))

    def test_import_template_downloadable(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse('exam_import_template'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('spreadsheetml', response['Content-Type'])

    def test_import_xlsx_adds_questions(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(['Savol', 'Turi', 'Ball', 'Variantlar', 'To‘g‘ri', 'Izoh'])
        ws.append(['5+5?', 'Bir javob', 2, '9 | 10 | 11', 'B', 'izoh'])
        ws.append(['7*8?', 'Raqam / formula', 1, '', '56', ''])
        buffer = BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('exam_import'), {
            'exam_id': self.exam.pk,
            'file': (buffer, 'savollar.xlsx'),
        })
        self.assertRedirects(response, reverse('exam_detail', args=[self.exam.pk]))
        self.assertEqual(Question.objects.filter(exam=self.exam).count(), 3)

    def test_auto_test_creates_draft(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('exam_auto_create'), {
            'subject_id': self.subject.pk, 'class_group_id': self.cls.pk,
            'count': '5', 'title': 'Avto tarix',
        })
        self.assertEqual(response.status_code, 302)
        auto = Exam.objects.get(title='Avto tarix')
        self.assertEqual(auto.status, Exam.Status.DRAFT)
        self.assertEqual(auto.questions.count(), 1)  # only 1 bank question exists

    def test_certificate_issue_and_verify(self):
        attempt = ExamAttempt.objects.create(
            exam=self.exam, student=self.student, status='submitted',
            score=9, max_score=10, submitted_at=timezone.now())
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('certificate_issue'), {'attempt_id': attempt.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn('pdf', response['Content-Type'])
        cert = Certificate.objects.get()
        self.assertEqual(cert.score_text, '90.0% (9/10 ball)')
        verify = self.client.get(reverse('certificate_verify', args=[cert.code]))
        self.assertEqual(verify.status_code, 200)
        self.assertIn('haqiqiy', verify.content.decode())

    def test_certificate_blocked_under_80(self):
        attempt = ExamAttempt.objects.create(
            exam=self.exam, student=self.student, status='submitted',
            score=5, max_score=10, submitted_at=timezone.now())
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('certificate_issue'), {'attempt_id': attempt.pk})
        self.assertRedirects(response, reverse('exam_detail', args=[self.exam.pk]))
        self.assertFalse(Certificate.objects.exists())
