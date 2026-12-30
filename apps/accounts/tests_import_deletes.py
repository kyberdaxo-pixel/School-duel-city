"""Excel import (ready logins/passwords), superadmin deletes, class form,
seasons management and Telegram webhook/cron."""
import io
import json

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.duels.models import LeagueSeason
from apps.schools.models import AcademicYear, ClassGroup, Enrollment, School, Subject
from .models import User


def make_xlsx(headers, rows):
    from openpyxl import Workbook
    buffer = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    wb.save(buffer)
    buffer.seek(0)
    buffer.name = 'import.xlsx'
    return buffer


class ImportDeleteBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Import school', code='IMP1')
        self.year = AcademicYear.objects.create(
            school=self.school, name='2026-2027', start_date='2026-09-01', end_date='2027-06-30')
        self.class_a = ClassGroup.objects.create(
            school=self.school, academic_year=self.year, name='9-A', grade=9)
        self.math = Subject.objects.create(name='Matematika', code='MAT', is_global=True)
        self.director = User.objects.create_user(
            username='imp_director', password='Test12345!', role='school_admin', school=self.school)
        self.teacher = User.objects.create_user(
            username='imp_teacher', password='Test12345!', role='teacher', school=self.school)
        from apps.schools.models import TeacherAssignment
        TeacherAssignment.objects.create(teacher=self.teacher, class_group=self.class_a, subject=self.math)
        self.root = User.objects.create_user(
            username='imp_root', password='Test12345!', role='superadmin', is_superuser=True, is_staff=True)


class ExcelImportTests(ImportDeleteBase):
    def test_director_imports_ready_logins_and_passwords(self):
        self.client.force_login(self.director)
        upload = make_xlsx(
            ['username', 'password', 'first_name', 'last_name', 'role', 'class_name', 'subjects'],
            [
                ['jasur.k', 'Jasur123!', 'Jasur', 'Karimov', 'student', '9-A', ''],
                ['dilnoza.r', '', 'Dilnoza', 'Rahimova', 'teacher', '9-A', 'Matematika'],
                ['jasur.k', 'Whatever1!', 'Takroriy', 'User', 'student', '9-A', ''],  # duplicate -> skipped
                ['madina.s', '', 'Madina', 'S', 'oquvchi', '9-A', ''],  # Uzbek role word
            ])
        response = self.client.post('/users/import/', {'file': upload, 'school': self.school.pk})
        self.assertEqual(response.status_code, 200)
        jasur = User.objects.get(username='jasur.k')
        self.assertTrue(jasur.check_password('Jasur123!'))
        self.assertEqual(jasur.school, self.school)
        self.assertTrue(jasur.enrollments.filter(class_group=self.class_a).exists())
        dilnoza = User.objects.get(username='dilnoza.r')
        self.assertEqual(dilnoza.role, 'teacher')
        self.assertEqual(dilnoza.teacher_assignments.count(), 1)
        self.assertEqual(dilnoza.teacher_assignments.get().class_group, self.class_a)
        self.assertTrue(dilnoza.must_change_password)  # auto-generated
        self.assertTrue(User.objects.filter(username='madina.s').exists())
        self.assertContains(response, 'Bazaga qo‘shildi (3)')

    def test_weak_file_password_is_strengthened_not_fatal(self):
        self.client.force_login(self.director)
        upload = make_xlsx(
            ['login', 'parol', 'ism', 'familiya', 'rol', 'sinf'],
            [['weakuser', '123', 'Zaif', 'Parol', 'student', '9-A']])
        response = self.client.post('/users/import/', {'file': upload, 'school': self.school.pk})
        self.assertEqual(response.status_code, 200)
        user = User.objects.get(username='weakuser')
        self.assertFalse(user.check_password('123'))
        self.assertTrue(user.must_change_password)

    def test_teacher_imports_students_with_ready_password(self):
        self.client.force_login(self.teacher)
        upload = make_xlsx(
            ['first_name', 'last_name', 'username', 'password'],
            [['Otabek', 'R', 'otabek_r', 'Otabek123!'], ['Nigina', 'T', '', '']])
        response = self.client.post(f'/sinfim/import/', {
            'class_group': self.class_a.pk, 'file': upload})
        self.assertEqual(response.status_code, 200)
        student = User.objects.get(username='otabek_r')
        self.assertTrue(student.check_password('Otabek123!'))
        self.assertEqual(student.school, self.school)
        self.assertTrue(student.enrollments.filter(class_group=self.class_a).exists())

    def test_import_template_downloads(self):
        self.client.force_login(self.director)
        response = self.client.get('/users/import/template.xlsx/')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'PK'))


class DeleteAndClassFormTests(ImportDeleteBase):
    def test_superadmin_deletes_user_school_and_class(self):
        victim = User.objects.create_user(
            username='victim', password='Test12345!', role='student', school=self.school)
        self.client.force_login(self.director)
        # Director cannot permanently delete users.
        self.assertEqual(self.client.post(f'/users/{victim.pk}/delete/').status_code, 403)
        self.client.force_login(self.root)
        self.client.post(f'/users/{victim.pk}/delete/')
        self.assertFalse(User.objects.filter(username='victim').exists())
        empty_class = ClassGroup.objects.create(
            school=self.school, academic_year=self.year, name='11-B', grade=11)
        self.client.post(f'/classes/{empty_class.pk}/delete/')
        self.assertFalse(ClassGroup.objects.filter(pk=empty_class.pk).exists())
        other = School.objects.create(name='To delete', code='DEL1')
        self.client.post(f'/schools/{other.pk}/delete/')
        self.assertFalse(School.objects.filter(code='DEL1').exists())

    def test_class_create_superadmin_picks_school_grade_and_name(self):
        other = School.objects.create(name='Second school', code='SEC1')
        other_year = AcademicYear.objects.create(
            school=other, name='2026-2027', start_date='2026-09-01', end_date='2027-06-30')
        self.client.force_login(self.root)
        response = self.client.post('/classes/create/', {
            'school': other.pk, 'academic_year': other_year.pk, 'grade': 10, 'name': '10-C'})
        self.assertEqual(response.status_code, 302)
        created = ClassGroup.objects.get(name='10-C')
        self.assertEqual(created.school, other)
        self.assertEqual(created.grade, 10)
        # grade validation
        response = self.client.post('/classes/create/', {
            'school': other.pk, 'academic_year': other_year.pk, 'grade': 12, 'name': 'Bad'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ClassGroup.objects.filter(name='Bad').exists())

    def test_season_management(self):
        self.client.force_login(self.root)
        response = self.client.post('/duels/seasons/create/', {
            'name': '2026-2027 Liga', 'start_date': '2026-09-01', 'end_date': '2027-06-30',
            'status': 'draft'})
        self.assertEqual(response.status_code, 302)
        season = LeagueSeason.objects.get(name='2026-2027 Liga')
        self.client.post(f'/duels/seasons/{season.pk}/activate/')
        season.refresh_from_db()
        self.assertEqual(season.status, 'active')
        self.assertEqual(self.client.get('/duels/seasons/').status_code, 200)
        self.client.post(f'/duels/seasons/{season.pk}/delete/')
        self.assertFalse(LeagueSeason.objects.filter(pk=season.pk).exists())


@override_settings(TELEGRAM_ENABLED=True, TELEGRAM_BOT_TOKEN='x',
                   TELEGRAM_WEBHOOK_SECRET='wh-secret', CRON_SECRET='cron-secret',
                   TELEGRAM_ADMIN_CHAT_ID='42')
class TelegramServerlessTests(TestCase):
    def test_webhook_requires_secret_and_handles_message(self):
        from unittest.mock import patch
        from apps.telegram_bot import client
        payload = json.dumps({'message': {'chat': {'id': 555}, 'text': '/start'}})
        bad = self.client.post('/telegram/webhook/', data=payload, content_type='application/json')
        self.assertEqual(bad.status_code, 403)
        with patch.object(client, 'send_message', return_value=True):
            ok = self.client.post('/telegram/webhook/', data=payload,
                                  content_type='application/json',
                                  HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='wh-secret')
        self.assertEqual(ok.status_code, 200)

    def test_cron_scan_requires_secret(self):
        self.assertEqual(self.client.get('/api/telegram/hourly/').status_code, 403)
        from unittest.mock import patch
        with patch('apps.telegram_bot.services.send_admin_scan', return_value=True):
            response = self.client.get('/api/telegram/hourly/', HTTP_AUTHORIZATION='Bearer cron-secret')
        self.assertEqual(response.status_code, 200)
