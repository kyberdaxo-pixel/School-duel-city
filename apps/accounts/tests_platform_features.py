"""Platform features: global subjects, teacher creation, change requests,
Sinfim (teacher class), role sidebars and tenant isolation."""
import io
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.exams.models import Answer, Exam, ExamAttempt, Question, QuestionOption
from apps.schools.models import (
    AcademicYear, ClassGroup, Enrollment, School, Subject, TeacherAssignment,
)
from .models import ProfileChangeRequest, User


class PlatformFeatureBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Main school', code='MAIN')
        self.other_school = School.objects.create(name='Other school', code='OTHER')
        self.year = AcademicYear.objects.create(
            school=self.school, name='2026-2027', start_date='2026-09-01',
            end_date='2027-06-30', is_current=True)
        self.other_year = AcademicYear.objects.create(
            school=self.other_school, name='2026-2027', start_date='2026-09-01',
            end_date='2027-06-30', is_current=True)
        self.class_a = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.class_b = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='9-B', grade=9)
        self.other_class = ClassGroup.objects.create(
            school=self.other_school, academic_year=self.other_year, name='9-A', grade=9)
        self.math = Subject.objects.create(name='Matematika', code='MAT', is_global=True, school=None)
        self.physics = Subject.objects.create(name='Fizika', code='PHY', is_global=True, school=None)
        self.director = User.objects.create_user(
            username='director1', password='Test12345!', role='school_admin', school=self.school)
        self.other_director = User.objects.create_user(
            username='director2', password='Test12345!', role='school_admin', school=self.other_school)
        self.root = User.objects.create_user(
            username='root1', password='Test12345!', role='superadmin', is_superuser=True, is_staff=True)
        self.teacher = User.objects.create_user(
            username='teacher1', password='Test12345!', role='teacher', school=self.school,
            first_name='Dilnoza', last_name='Rahimova')
        TeacherAssignment.objects.create(teacher=self.teacher, class_group=self.class_a, subject=self.math)
        self.student = User.objects.create_user(
            username='student1', password='Test12345!', role='student', school=self.school,
            first_name='Jasur', last_name='Karimov')
        Enrollment.objects.create(student=self.student, class_group=self.class_a, academic_year=self.year)


class GlobalSubjectTests(PlatformFeatureBase):
    def test_superadmin_creates_global_subject_for_all_schools(self):
        self.client.force_login(self.root)
        response = self.client.post('/subjects/create/', {'name': 'Informatika', 'code': 'INF'})
        self.assertEqual(response.status_code, 302)
        subject = Subject.objects.get(name='Informatika')
        self.assertTrue(subject.is_global)
        self.assertIsNone(subject.school)
        self.assertIn(subject, Subject.catalog_for_school(self.other_school))

    def test_school_director_cannot_edit_or_delete_global_subject(self):
        self.client.force_login(self.director)
        self.assertEqual(self.client.get(f'/subjects/{self.math.id}/edit/').status_code, 403)
        self.assertEqual(self.client.post(f'/subjects/{self.math.id}/delete/').status_code, 403)
        self.assertTrue(Subject.objects.filter(pk=self.math.pk).exists())

    def test_school_directory_and_subjects_in_sidebar(self):
        self.client.force_login(self.root)
        response = self.client.get('/dashboard/')
        self.assertContains(response, 'Fanlar katalogi')
        self.assertContains(response, 'Maktablar ro‘yxati')

    def test_superadmin_can_add_school_and_open_it(self):
        self.client.force_login(self.root)
        response = self.client.post('/schools/create/', {
            'name': 'New school', 'code': 'NEW1', 'tariff': 'pilot_free',
            'rating': 1200, 'map_x': 50, 'map_y': 50, 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        school = School.objects.get(code='NEW1')
        self.assertEqual(self.client.get(f'/schools/{school.id}/').status_code, 200)


class TeacherCreationTests(PlatformFeatureBase):
    def test_teacher_with_multiple_subjects_and_no_class_no_error(self):
        self.client.force_login(self.director)
        response = self.client.post('/users/create/', {
            'username': 'new_teacher', 'first_name': 'Aziza', 'last_name': 'N', 'email': '',
            'phone': '', 'telegram_chat_id': '', 'role': 'teacher',
            'school': self.school.pk, 'is_active': 'on',
            'subjects': [self.math.pk, self.physics.pk],
        })
        # Blank password -> auto-generated, lands on the user card.
        self.assertEqual(response.status_code, 302)
        teacher = User.objects.get(username='new_teacher')
        self.assertEqual(teacher.role, 'teacher')
        self.assertEqual(teacher.teacher_assignments.count(), 2)
        self.assertTrue(all(a.class_group_id is None for a in teacher.teacher_assignments.all()))
        detail = self.client.get(f'/users/{teacher.pk}/')
        self.assertContains(detail, 'Auto-generatsiya qilingan login va parol')
        # The generated password is shown only once.
        detail2 = self.client.get(f'/users/{teacher.pk}/')
        self.assertNotContains(detail2, 'Auto-generatsiya qilingan login va parol')

    def test_teacher_with_class_assignment(self):
        self.client.force_login(self.director)
        response = self.client.post('/users/create/', {
            'username': 'teacher_with_class', 'first_name': 'Bobur', 'last_name': 'T', 'email': '',
            'phone': '', 'telegram_chat_id': '', 'role': 'teacher',
            'school': self.school.pk, 'is_active': 'on',
            'password1': 'StrongPass123!', 'password2': 'StrongPass123!',
            'subjects': [self.math.pk], 'class_group': self.class_a.pk,
        })
        self.assertEqual(response.status_code, 302)
        teacher = User.objects.get(username='teacher_with_class')
        assignment = teacher.teacher_assignments.get()
        self.assertEqual(assignment.class_group, self.class_a)

    def test_role_edit_from_admin_panel(self):
        self.client.force_login(self.director)
        response = self.client.post(f'/users/{self.student.pk}/', {
            'first_name': 'Jasur', 'last_name': 'Karimov', 'email': '', 'phone': '',
            'telegram_chat_id': '', 'role': 'teacher', 'school': self.school.pk,
            'is_active': 'on', 'subjects': [self.physics.pk], 'class_group': self.class_b.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.role, 'teacher')
        self.assertEqual(self.student.teacher_assignments.get().subject, self.physics)

    def test_other_school_director_cannot_open_user(self):
        self.client.force_login(self.other_director)
        self.assertEqual(self.client.get(f'/users/{self.student.pk}/').status_code, 403)


class ChangeRequestTests(PlatformFeatureBase):
    def test_student_class_change_approved_by_director(self):
        self.client.force_login(self.student)
        response = self.client.post('/profile/', {
            'form_type': 'change_request', 'class_group': self.class_b.pk, 'reason': 'test',
        })
        self.assertEqual(response.status_code, 302)
        change = ProfileChangeRequest.objects.get(user=self.student)
        self.assertTrue(change.is_pending)
        self.assertTrue(change.change_class)
        # Other school director cannot review.
        self.client.force_login(self.other_director)
        self.assertEqual(self.client.post(f'/change-requests/{change.id}/review/', {'decision': 'approve'}).status_code, 403)
        # Own director approves -> enrollment moves.
        self.client.force_login(self.director)
        response = self.client.post(f'/change-requests/{change.id}/review/', {'decision': 'approve'})
        self.assertEqual(response.status_code, 302)
        enrollment = Enrollment.objects.get(student=self.student, academic_year=self.year)
        self.assertEqual(enrollment.class_group, self.class_b)
        change.refresh_from_db()
        self.assertEqual(change.status, 'approved')

    def test_teacher_subject_change_approved_by_superadmin(self):
        self.client.force_login(self.teacher)
        self.client.post('/profile/', {
            'form_type': 'change_request', 'subjects': [self.physics.pk],
        })
        change = ProfileChangeRequest.objects.get(user=self.teacher)
        self.assertTrue(change.change_subjects)
        self.client.force_login(self.root)
        self.client.post(f'/change-requests/{change.id}/review/', {'decision': 'approve'})
        subjects = set(self.teacher.teacher_assignments.values_list('subject', flat=True))
        self.assertEqual(subjects, {self.physics.pk})


class MyClassTests(PlatformFeatureBase):
    def _make_attempt(self):
        now = timezone.now()
        exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.math,
            class_group=self.class_a, title='Matematika testi',
            starts_at=now - timedelta(hours=2), ends_at=now + timedelta(hours=2),
            status=Exam.Status.PUBLISHED, created_by=self.teacher)
        question = Question.objects.create(exam=exam, text='2+2 nimaga teng?', kind='single', points=1, order=1)
        wrong = QuestionOption.objects.create(question=question, text='3', order=1)
        QuestionOption.objects.create(question=question, text='4', is_correct=True, order=2)
        attempt = ExamAttempt.objects.create(
            exam=exam, student=self.student, status='submitted', score=0, max_score=1)
        answer = Answer.objects.create(attempt=attempt, question=question, is_correct=False, points_awarded=0)
        answer.selected_options.add(wrong)
        return attempt

    def test_teacher_sees_only_own_class_and_sidebar(self):
        self.client.force_login(self.teacher)
        response = self.client.get('/sinfim/')
        self.assertContains(response, 'Sinfim')
        self.assertContains(response, 'Jasur Karimov')
        self.assertNotContains(response, 'Fanlar katalogi')

    def test_teacher_manual_add_and_excel_import(self):
        self.client.force_login(self.teacher)
        response = self.client.post('/sinfim/students/add/', {
            'class_group': self.class_a.pk, 'first_name': 'Madina', 'last_name': 'S',
            'username': '', 'email': '',
        })
        self.assertIn(response.status_code, (302,))
        student = User.objects.get(first_name='Madina', role='student')
        self.assertTrue(student.enrollments.filter(class_group=self.class_a).exists())
        self.assertEqual(student.school, self.school)

        from openpyxl import Workbook
        buffer = io.BytesIO()
        wb = Workbook(); ws = wb.active
        ws.append(['first_name', 'last_name', 'username'])
        ws.append(['Otabek', 'R', 'otabek_r'])
        ws.append(['Nigina', 'T', ''])
        wb.save(buffer); buffer.seek(0)
        buffer.name = 'students.xlsx'
        response = self.client.post('/sinfim/import/', {
            'class_group': self.class_a.pk, 'file': buffer,
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(username='otabek_r').exists())
        self.assertTrue(User.objects.filter(first_name='Nigina').exists())

    def test_teacher_attempt_breakdown_shows_mistake(self):
        attempt = self._make_attempt()
        self.client.force_login(self.teacher)
        response = self.client.get(f'/sinfim/students/{self.student.id}/attempts/{attempt.id}/')
        self.assertContains(response, '2+2')
        self.assertContains(response, 'To‘g‘ri javob')

    def test_other_school_teacher_cannot_see_student(self):
        other_teacher = User.objects.create_user(
            username='other_teacher', password='Test12345!', role='teacher', school=self.other_school)
        TeacherAssignment.objects.create(teacher=other_teacher, class_group=self.other_class, subject=self.math)
        self.client.force_login(other_teacher)
        attempt = self._make_attempt()
        self.assertEqual(self.client.get(f'/sinfim/students/{self.student.id}/').status_code, 403)
        self.assertEqual(self.client.get(f'/sinfim/students/{self.student.id}/attempts/{attempt.id}/').status_code, 403)

    def test_class_report_downloads(self):
        self._make_attempt()
        self.client.force_login(self.teacher)
        xlsx = self.client.get(f'/sinfim/report.xlsx/?class={self.class_a.pk}')
        self.assertEqual(xlsx.status_code, 200)
        pdf = self.client.get(f'/sinfim/report.pdf/?class={self.class_a.pk}')
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(b'%PDF' in b''.join(pdf.streaming_content) if hasattr(pdf, 'streaming_content') else pdf.content.startswith(b'%PDF'))

    def test_student_sidebar_has_my_results(self):
        factor = User.objects.create_user(
            username='sidebar_student', password='Test12345!', role='student', school=self.other_school)
        self.client.force_login(factor)
        response = self.client.get('/my-results/')
        self.assertContains(response, 'Natijalarim')
