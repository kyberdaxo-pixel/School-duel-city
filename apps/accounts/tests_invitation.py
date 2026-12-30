from datetime import timedelta
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from apps.schools.models import School
from .models import InvitationCode, User


class InvitationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Invite school', code='INVITE')
        self.invitation = InvitationCode.objects.create(school=self.school, code='ONCE-123', role='student', expires_at=timezone.now() + timedelta(days=1))

    def test_single_use_registration(self):
        response = self.client.post(reverse('register', args=[self.invitation.code]), {
            'username': 'invited', 'first_name': 'Invited', 'last_name': 'User',
            'password1': 'StrongPass123!', 'password2': 'StrongPass123!',
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='invited')
        self.assertEqual(user.school, self.school)
        self.assertEqual(user.role, 'student')
        self.invitation.refresh_from_db()
        self.assertIsNotNone(self.invitation.used_at)
        self.assertEqual(self.client.get(reverse('register', args=[self.invitation.code])).status_code, 400)

    def test_public_superadmin_invitation_is_rejected(self):
        self.invitation.role = 'superadmin'
        self.invitation.save(update_fields=['role'])
        response = self.client.get(reverse('register', args=[self.invitation.code]))
        self.assertEqual(response.status_code, 400)
