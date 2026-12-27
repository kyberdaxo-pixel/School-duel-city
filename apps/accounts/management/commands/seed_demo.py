"""Optional demo tenant for local previews; no credentials are stored in source."""
import os
from datetime import timedelta
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from apps.accounts.models import User
from apps.schools.models import School, AcademicYear, ClassGroup, Subject, Enrollment
from apps.exams.models import Exam, Question


class Command(BaseCommand):
    help = 'Seed a small demonstration tenant. Set DEMO_STUDENT_PASSWORD first.'

    def handle(self, *args, **options):
        password = os.environ.get('DEMO_STUDENT_PASSWORD')
        if not password:
            raise CommandError('Set DEMO_STUDENT_PASSWORD in the environment.')
        school, _ = School.objects.get_or_create(code='DEMO-01', defaults={'name': 'Demo Maktab', 'official_name': 'Demo Maktab', 'rating': 1280, 'map_x': 35, 'map_y': 45})
        year, _ = AcademicYear.objects.get_or_create(school=school, name='2026–2027', defaults={'start_date': '2026-09-01', 'end_date': '2027-06-30', 'is_current': True})
        class_group, _ = ClassGroup.objects.get_or_create(school=school, academic_year=year, name='9-A', defaults={'grade': 9})
        subject, _ = Subject.objects.get_or_create(school=school, name='Matematika', defaults={'code': 'MAT'})
        student, created = User.objects.get_or_create(username='demo_student', defaults={'first_name': 'Demo', 'last_name': 'O‘quvchi', 'role': 'student', 'school': school})
        if created:
            student.set_password(password)
            student.save()
        Enrollment.objects.get_or_create(student=student, academic_year=year, defaults={'class_group': class_group})
        exam, created = Exam.objects.get_or_create(school=school, academic_year=year, subject=subject, class_group=class_group, title='Demo shanba imtihoni', defaults={'starts_at': timezone.now() - timedelta(hours=1), 'ends_at': timezone.now() + timedelta(days=1), 'status': 'published', 'duration_minutes': 60, 'passing_score': 50})
        if created:
            Question.objects.create(exam=exam, text='2 + 2 = ?', kind='numeric', correct_numeric_answer='4', points=1)
        self.stdout.write(self.style.SUCCESS('Demo tenant tayyor. Demo akkaunt paroli environment orqali yuborildi.'))
