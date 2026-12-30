from django.test import TestCase

from apps.accounts.models import User
from .models import School, AcademicYear, ClassGroup, Enrollment, Subject, TeacherAssignment, ParentLink


class PromotionTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Promotion school', code='PROMOTE')
        from apps.billing.features import grant_tariff
        grant_tariff(self.school, 'premium')
        self.old_year = AcademicYear.objects.create(
            school=self.school, name='2025–2026', start_date='2025-09-01', end_date='2026-06-30',
        )
        self.new_year = AcademicYear.objects.create(
            school=self.school, name='2026–2027', start_date='2026-09-01', end_date='2027-06-30',
        )
        self.old_class = ClassGroup.objects.create(
            school=self.school, academic_year=self.old_year, name='9-A', grade=9,
        )
        self.target_class = ClassGroup.objects.create(
            school=self.school, academic_year=self.new_year, name='10-A', grade=10,
        )
        self.student = User.objects.create_user(
            username='promoted_student', password='Test12345!', role='student', school=self.school,
        )
        self.old_enrollment = Enrollment.objects.create(
            student=self.student, class_group=self.old_class, academic_year=self.old_year,
        )
        self.admin = User.objects.create_user(
            username='promotion_admin', password='Test12345!', role='school_admin', school=self.school,
        )
        self.client.force_login(self.admin)

    def test_promotion_moves_student_and_archives_old_class(self):
        response = self.client.post(f'/classes/{self.old_class.id}/promote/', {
            'academic_year': self.new_year.pk, 'new_name': '10-A',
        })
        self.assertEqual(response.status_code, 302)
        self.old_enrollment.refresh_from_db()
        self.old_class.refresh_from_db()
        self.assertFalse(self.old_enrollment.is_active)
        self.assertTrue(self.old_class.is_archived)
        new_enrollment = Enrollment.objects.get(student=self.student, academic_year=self.new_year)
        self.assertEqual(new_enrollment.class_group, self.target_class)
        self.assertTrue(new_enrollment.is_active)

    def test_enrollment_create_validates_school_and_year(self):
        student = User.objects.create_user(
            username='enrolled_student', password='Test12345!', role='student', school=self.school,
        )
        response = self.client.post(f'/enrollments/create/?school={self.school.pk}', {
            'student': student.pk, 'class_group': self.target_class.pk,
            'academic_year': self.new_year.pk, 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        enrollment = Enrollment.objects.get(student=student, academic_year=self.new_year)
        self.assertEqual(enrollment.class_group, self.target_class)
        self.assertTrue(enrollment.is_active)

    def test_school_admin_cannot_promote_another_schools_class(self):
        other_school = School.objects.create(name='Other school', code='OTHER')
        other_year = AcademicYear.objects.create(
            school=other_school, name='2026–2027', start_date='2026-09-01', end_date='2027-06-30',
        )
        other_class = ClassGroup.objects.create(
            school=other_school, academic_year=other_year, name='9-B', grade=9,
        )
        response = self.client.post(f'/classes/{other_class.id}/promote/', {
            'academic_year': self.new_year.pk, 'new_name': '10-B',
        })
        self.assertEqual(response.status_code, 403)
        other_class.refresh_from_db()
        self.assertFalse(other_class.is_archived)

    def test_enrollment_rejects_cross_school_student(self):
        other_school = School.objects.create(name='Other student school', code='OTHER-STUDENT')
        other_student = User.objects.create_user(
            username='other_school_student', password='Test12345!', role='student', school=other_school,
        )
        response = self.client.post('/enrollments/create/', {
            'student': other_student.pk, 'class_group': self.target_class.pk,
            'academic_year': self.new_year.pk, 'is_active': 'on',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Enrollment.objects.filter(student=other_student).exists())

    def test_relationships_are_tenant_scoped(self):
        other_school = School.objects.create(name='Other relationship school', code='OTHER-REL')
        response = self.client.get(f'/schools/{other_school.id}/relationships/')
        self.assertEqual(response.status_code, 403)
        response = self.client.get(f'/schools/{self.school.id}/relationships/')
        self.assertEqual(response.status_code, 200)

    def test_teacher_and_parent_relationships_can_be_created(self):
        teacher = User.objects.create_user(
            username='class_teacher', password='Test12345!', role='teacher', school=self.school,
        )
        parent = User.objects.create_user(
            username='class_parent', password='Test12345!', role='parent', school=self.school,
        )
        subject = Subject.objects.create(school=self.school, name='Mathematics')
        response = self.client.post(f'/schools/{self.school.id}/relationships/', {
            'action': 'teacher', 'teacher': teacher.pk,
            'class_group': self.target_class.pk, 'subject': subject.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(TeacherAssignment.objects.filter(
            teacher=teacher, class_group=self.target_class, subject=subject,
        ).exists())
        response = self.client.post(f'/schools/{self.school.id}/relationships/', {
            'action': 'parent', 'parent': parent.pk, 'student': self.student.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ParentLink.objects.filter(parent=parent, student=self.student).exists())
