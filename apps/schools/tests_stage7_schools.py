"""Stage 7 tests: attendance journal + weak topics."""
import datetime

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.schools.models import AcademicYear, Attendance, ClassGroup, Enrollment, School, Subject
from apps.schools.services import class_weak_topics


class AttendanceTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Att School')
        self.year = AcademicYear.objects.create(school=self.school, name='2026-2027',
                                                start_date=datetime.date(2026, 9, 1),
                                                end_date=datetime.date(2027, 5, 31), is_current=True)
        self.subject = Subject.objects.create(name='Kimyo')
        self.cls = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='6-A', grade=6)
        self.teacher = User.objects.create_user(username='att_t', first_name='AT', role='teacher', school=self.school)
        self.student = User.objects.create_user(username='att_s', first_name='AS', role='student', school=self.school)
        Enrollment.objects.create(student=self.student, class_group=self.cls, academic_year=self.year, is_active=True)
        from apps.schools.models import TeacherAssignment
        TeacherAssignment.objects.create(teacher=self.teacher, subject=self.subject, class_group=self.cls)

    def test_attendance_save_and_read(self):
        self.client.force_login(self.teacher)
        response = self.client.post(reverse('attendance'), {
            'class_group_id': self.cls.pk,
            'date': '2026-12-27',
            f'status_{self.student.pk}': 'late',
        })
        self.assertEqual(response.status_code, 302)
        record = Attendance.objects.get(student=self.student)
        self.assertEqual(record.status, 'late')
        page = self.client.get(reverse('attendance') + f'?class={self.cls.pk}&date=2026-12-27')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context['present_count'], 0)

    def test_weak_topics_empty_class(self):
        self.assertEqual(class_weak_topics(self.cls), [])
