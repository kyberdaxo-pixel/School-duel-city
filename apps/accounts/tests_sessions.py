from django.test import TestCase

from apps.schools.models import School
from .models import User, LoginSession


class SessionInvalidationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Session school', code='SESSION')
        self.user = User.objects.create_user(
            username='session_user', password='OldPass123!', role='student', school=self.school,
        )

    def login(self, client):
        response = client.post('/login/', {'username': self.user.username, 'password': 'OldPass123!'})
        self.assertEqual(response.status_code, 302)

    def test_revoking_one_device_logs_that_device_out(self):
        first = self.client_class()
        second = self.client_class()
        self.login(first)
        self.login(second)
        second_key = second.session.session_key
        login_session = LoginSession.objects.get(user=self.user, session_key=second_key)
        response = first.post(f'/sessions/{login_session.id}/revoke/')
        self.assertEqual(response.status_code, 302)
        response = second.get('/profile/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_password_change_invalidates_other_device(self):
        first = self.client_class()
        second = self.client_class()
        self.login(first)
        self.login(second)
        response = first.post('/profile/', {
            'form_type': 'password', 'old_password': 'OldPass123!',
            'new_password1': 'NewPass123!', 'new_password2': 'NewPass123!',
        })
        self.assertEqual(response.status_code, 302)
        response = second.get('/profile/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])
