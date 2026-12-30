from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from apps.accounts.models import User
from apps.schools.models import School, AcademicYear, ClassGroup, Subject, Enrollment
from apps.core.services import attendance_for_exam
from .models import Exam, Question, ExamAttempt, AbsenceExcuse


class AbsenceAndAutosaveTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Absence school', code='ABSENCE')
        self.year = AcademicYear.objects.create(school=self.school, name='2026–2027', start_date='2026-09-01', end_date='2027-06-30')
        self.class_group = ClassGroup.objects.create(school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.subject = Subject.objects.create(school=self.school, name='Math')
        self.student = User.objects.create_user(username='absent_student', password='Test12345!', role='student', school=self.school)
        self.other = User.objects.create_user(username='present_student', password='Test12345!', role='student', school=self.school)
        for student in (self.student, self.other):
            Enrollment.objects.create(student=student, class_group=self.class_group, academic_year=self.year)
        self.exam = Exam.objects.create(school=self.school, academic_year=self.year, class_group=self.class_group, subject=self.subject, title='Absence exam', starts_at=timezone.now() - timedelta(hours=1), ends_at=timezone.now() + timedelta(days=1), status='published')
        self.question = Question.objects.create(exam=self.exam, text='2+2?', kind='numeric', correct_numeric_answer='4', points=1)

    def test_approved_excuse_is_excluded_from_penalty_denominator(self):
        ExamAttempt.objects.create(exam=self.exam, student=self.other, status='submitted', score=1, max_score=1)
        AbsenceExcuse.objects.create(exam=self.exam, student=self.student, reason='Medical', status='approved')
        info = attendance_for_exam(self.exam)
        self.assertEqual(info['eligible_total'], 1)
        self.assertEqual(info['attempted'], 1)
        self.assertFalse(info['applies'])

    def test_autosave_persists_answer_without_submitting(self):
        self.client.force_login(self.student)
        attempt = ExamAttempt.objects.create(exam=self.exam, student=self.student)
        response = self.client.post(f'/exams/{self.exam.id}/autosave/', {'attempt': attempt.id, f'question_{self.question.id}_numeric': '4'})
        self.assertEqual(response.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'in_progress')
        self.assertEqual(attempt.score, 1)

    def test_student_cannot_autosave_another_students_attempt(self):
        other_attempt = ExamAttempt.objects.create(exam=self.exam, student=self.other)
        self.client.force_login(self.student)
        response = self.client.post(f'/exams/{self.exam.id}/autosave/', {
            'attempt': other_attempt.id, f'question_{self.question.id}_numeric': '4',
        })
        self.assertEqual(response.status_code, 403)
        other_attempt.refresh_from_db()
        self.assertEqual(other_attempt.score, 0)

    def test_deadline_autosave_automatically_submits(self):
        attempt = ExamAttempt.objects.create(exam=self.exam, student=self.student)
        self.client.force_login(self.student)
        # Save while the attempt is still open; a later deadline callback must
        # preserve that answer rather than accepting new answers after deadline.
        self.client.post(f'/exams/{self.exam.id}/autosave/', {
            'attempt': attempt.id, f'question_{self.question.id}_numeric': '4',
        })
        ExamAttempt.objects.filter(pk=attempt.pk).update(started_at=timezone.now() - timedelta(minutes=61))
        attempt.refresh_from_db()
        response = self.client.post(f'/exams/{self.exam.id}/autosave/', {
            'attempt': attempt.id, f'question_{self.question.id}_numeric': '4',
        })
        self.assertEqual(response.status_code, 409)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'auto_submitted')
        self.assertEqual(attempt.score, 1)

    def test_final_post_after_exam_end_preserves_last_answers(self):
        attempt = ExamAttempt.objects.create(exam=self.exam, student=self.student)
        self.exam.ends_at = timezone.now() - timedelta(minutes=1)
        self.exam.save(update_fields=['ends_at'])
        self.client.force_login(self.student)
        response = self.client.post(f'/exams/{self.exam.id}/take/', {
            'action': 'submit', f'question_{self.question.id}_numeric': '4',
        })
        self.assertEqual(response.status_code, 302)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'auto_submitted')
        self.assertEqual(attempt.score, 1)

    def test_attempted_student_with_approved_excuse_still_counts(self):
        ExamAttempt.objects.create(exam=self.exam, student=self.student, status='submitted', score=1, max_score=1)
        ExamAttempt.objects.create(exam=self.exam, student=self.other, status='submitted', score=1, max_score=1)
        AbsenceExcuse.objects.create(exam=self.exam, student=self.student, reason='Medical', status='approved')
        info = attendance_for_exam(self.exam)
        self.assertEqual(info['eligible_total'], 2)
        self.assertEqual(info['attempted'], 2)
        self.assertEqual(info['excused'], 0)
