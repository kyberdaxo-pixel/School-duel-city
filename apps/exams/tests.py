from datetime import timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone
from django.http import QueryDict

from apps.accounts.models import User
from apps.schools.models import School, AcademicYear, ClassGroup, Subject, Enrollment
from apps.core.services import attendance_for_exam
from .models import Exam, Question, QuestionOption, ExamAttempt, Answer
from .services import finish_attempt, save_answers, get_or_create_attempt


class ExamFlowTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Test Maktab', code='TEST-1')
        self.year = AcademicYear.objects.create(school=self.school, name='2026–2027', start_date='2026-09-01', end_date='2027-06-30', is_current=True)
        self.class_group = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.subject = Subject.objects.create(school=self.school, name='Matematika')
        self.student = User.objects.create_user(username='student1', password='Test12345!', role='student', school=self.school, first_name='Test')
        Enrollment.objects.create(student=self.student, class_group=self.class_group, academic_year=self.year)
        self.exam = Exam.objects.create(
            school=self.school, academic_year=self.year, subject=self.subject, class_group=self.class_group,
            title='Test exam', starts_at=timezone.now() - timedelta(hours=1), ends_at=timezone.now() + timedelta(days=1),
            status=Exam.Status.PUBLISHED, duration_minutes=60,
        )
        self.numeric = Question.objects.create(exam=self.exam, text='2+2?', kind='numeric', correct_numeric_answer='4', points=2)
        self.choice = Question.objects.create(exam=self.exam, text='Choose', kind='single', points=1)
        self.correct = QuestionOption.objects.create(question=self.choice, text='4', is_correct=True)
        QuestionOption.objects.create(question=self.choice, text='5', is_correct=False)
        self.attempt = ExamAttempt.objects.create(exam=self.exam, student=self.student, max_score=3)

    def test_grading_and_submission(self):
        post = QueryDict('', mutable=True)
        post.setlist(f'question_{self.choice.id}', [str(self.correct.id)])
        post[f'question_{self.numeric.id}_numeric'] = '4,0'
        save_answers(self.attempt, post)
        self.assertEqual(self.attempt.score, Decimal('3.00'))
        finish_attempt(self.attempt, post)
        self.assertEqual(self.attempt.status, ExamAttempt.Status.SUBMITTED)
        self.assertEqual(self.attempt.answers.count(), 2)

    def test_timeout_keeps_saved_answer(self):
        post = QueryDict('', mutable=True)
        post[f'question_{self.numeric.id}_numeric'] = '4'
        save_answers(self.attempt, post)
        finish_attempt(self.attempt, automatic=True)
        self.assertEqual(self.attempt.status, ExamAttempt.Status.AUTO_SUBMITTED)
        self.assertEqual(self.attempt.score, Decimal('2.00'))

    def test_attendance_95_rule(self):
        other = User.objects.create_user(username='student2', password='Test12345!', role='student', school=self.school)
        Enrollment.objects.create(student=other, class_group=self.class_group, academic_year=self.year)
        ExamAttempt.objects.create(exam=self.exam, student=self.student, status='submitted', score=2, max_score=3)
        info = attendance_for_exam(self.exam)
        self.assertEqual(info['total'], 2)
        self.assertEqual(info['attempted'], 1)
        self.assertTrue(info['applies'])
        ExamAttempt.objects.create(exam=self.exam, student=other, status='submitted', score=2, max_score=3)
        self.assertFalse(attendance_for_exam(self.exam)['applies'])

    def test_other_school_cannot_open_exam(self):
        other_school = School.objects.create(name='Other', code='OTHER')
        other_user = User.objects.create_user(username='other', password='Test12345!', role='student', school=other_school)
        self.client.force_login(other_user)
        response = self.client.get(f'/exams/{self.exam.id}/')
        self.assertEqual(response.status_code, 403)

    def test_cross_school_enrollment_cannot_create_attempt(self):
        other_school = School.objects.create(name='Cross enrollment school', code='CROSS-ENROLL')
        other_student = User.objects.create_user(
            username='cross_enrollment_student', password='Test12345!', role='student', school=other_school,
        )
        # Even a manually inconsistent enrollment row must not bypass the
        # student-school tenant check in the attempt service.
        Enrollment.objects.create(student=other_student, class_group=self.class_group, academic_year=self.year)
        attempt, created = get_or_create_attempt(self.exam, other_student)
        self.assertIsNone(attempt)
        self.assertFalse(created)
        self.assertFalse(ExamAttempt.objects.filter(student=other_student).exists())
