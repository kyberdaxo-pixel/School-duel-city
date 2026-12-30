from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.schools.models import School
from .forms import InvitationCreateForm, UserCreateForm
from .models import InvitationCode, User


class RbacEnforcementTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='RBAC school', code='RBAC')
        self.other_school = School.objects.create(name='Other RBAC school', code='RBAC-OTHER')
        self.admin = User.objects.create_user(
            username='rbac_admin', password='Test12345!', role='school_admin', school=self.school,
        )
        self.client.force_login(self.admin)

    def user_data(self, username, role, school=None):
        return {
            'username': username, 'first_name': 'Test', 'last_name': 'User',
            'email': '', 'role': role, 'school': (school or self.school).pk,
            'password1': 'StrongPass123!', 'password2': 'StrongPass123!', 'is_active': 'on',
        }

    def test_school_admin_cannot_assign_platform_role(self):
        response = self.client.post('/users/create/', self.user_data('bad_moderator', 'moderator'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='bad_moderator').exists())

    def test_school_admin_can_assign_school_role_in_own_school(self):
        response = self.client.post('/users/create/', self.user_data('allowed_parent', 'parent'))
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='allowed_parent')
        self.assertEqual(user.role, 'parent')
        self.assertEqual(user.school, self.school)
        self.assertTrue(user.must_change_password)

    def test_school_admin_cannot_toggle_other_school_user(self):
        target = User.objects.create_user(
            username='other_school_target', password='Test12345!', role='student', school=self.other_school,
        )
        response = self.client.post(f'/users/{target.id}/toggle/')
        self.assertEqual(response.status_code, 403)
        target.refresh_from_db()
        self.assertTrue(target.is_active)

    def test_school_admin_cannot_create_platform_invitation(self):
        response = self.client.post('/invitations/create/', {
            'school': self.school.pk, 'code': 'BAD-PLATFORM', 'role': 'moderator',
            'expires_at': (timezone.now() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M'),
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(InvitationCode.objects.filter(code='BAD-PLATFORM').exists())

    def test_injected_cross_role_invitation_cannot_register(self):
        invitation = InvitationCode.objects.create(
            school=self.school, created_by=self.admin, code='INJECTED-ROLE', role='moderator',
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.client.logout()
        response = self.client.post(f'/register/{invitation.code}/', {
            'username': 'injected_moderator', 'first_name': 'Injected', 'last_name': 'User',
            'email': '', 'password1': 'StrongPass123!', 'password2': 'StrongPass123!',
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username='injected_moderator').exists())

    def test_superuser_forms_do_not_expose_superadmin_role(self):
        root = User.objects.create_user(
            username='rbac_root', password='Test12345!', role='superadmin',
            is_superuser=True, is_staff=True,
        )
        user_roles = dict(UserCreateForm(actor=root).fields['role'].choices)
        invitation_roles = dict(InvitationCreateForm(actor=root).fields['role'].choices)
        self.assertNotIn('superadmin', user_roles)
        self.assertNotIn('superadmin', invitation_roles)
