from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from apps.accounts.models import User
from apps.schools.models import School, AcademicYear, ClassGroup, Subject
from apps.exams.models import Exam
from .services import export_xlsx, export_pdf


class ExportTests(TestCase):
    def test_exports_are_real_files(self):
        school = School.objects.create(name='Export school', code='EXPORT')
        year = AcademicYear.objects.create(school=school, name='2026–2027', start_date='2026-09-01', end_date='2027-06-30')
        class_group = ClassGroup.objects.create(school=school, academic_year=year, name='9-A', grade=9)
        subject = Subject.objects.create(school=school, name='Math')
        exam = Exam.objects.create(school=school, academic_year=year, class_group=class_group, subject=subject, title='Export', starts_at=timezone.now(), ends_at=timezone.now() + timedelta(days=1))
        xlsx = export_xlsx(exam)
        pdf = export_pdf(exam)
        self.assertEqual(xlsx.status_code, 200)
        self.assertTrue(xlsx.content.startswith(b'PK'))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b'%PDF'))
