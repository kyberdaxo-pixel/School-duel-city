import os
from unittest.mock import patch
from django.core.management import call_command
from django.test import TestCase
from .models import User
from apps.schools.models import School


class SuperuserCommandTests(TestCase):
    def test_command_creates_hashed_superuser_without_source_password(self):
        with patch.dict(os.environ, {'DJANGO_SUPERUSER_PASSWORD': 'a-strong-test-password'}):
            call_command('create_platform_superuser', username='test_root', verbosity=0)
        user = User.objects.get(username='test_root')
        self.assertTrue(user.is_superuser)
        self.assertEqual(user.role, 'superadmin')
        self.assertTrue(user.check_password('a-strong-test-password'))
        self.assertNotEqual(user.password, 'a-strong-test-password')
        self.assertTrue(School.objects.filter(code='XALILULLOH').exists())

    def test_command_updates_existing_account_and_login_role(self):
        school = School.objects.create(name='Existing account school', code='EXISTING-ACCOUNT')
        user = User.objects.create_user(
            username='existing_root', password='old-test-password', role='student', school=school,
        )
        with patch.dict(os.environ, {'DJANGO_SUPERUSER_PASSWORD': 'new-strong-test-password'}):
            call_command('create_platform_superuser', username='existing_root', verbosity=0)
        user.refresh_from_db()
        self.assertEqual(user.role, 'superadmin')
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.check_password('new-strong-test-password'))
        response = self.client.post('/login/', {
            'username': 'existing_root', 'password': 'new-strong-test-password',
        })
        self.assertEqual(response.status_code, 302)
        dashboard = self.client.get(response['Location'])
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, 'Superadmin')
