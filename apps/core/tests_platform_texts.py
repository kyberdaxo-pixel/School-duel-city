from django.test import TestCase

from apps.accounts.models import User
from apps.core.models import PlatformText, TextAcknowledgement
from apps.schools.models import School


def make_user(username, role='teacher', school=None, **kw):
    return User.objects.create_user(
        username=username, password='Test12345!', role=role, school=school, **kw)


class PlatformTextModalTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Matn Maktab', code='TXT-1')
        self.superadmin = make_user(
            'root_texts', role='superadmin', is_superuser=True, is_staff=True)
        self.teacher = make_user('teacher_texts', role='teacher', school=self.school)

    def test_terms_modal_shown_on_entry_until_accepted(self):
        self.client.force_login(self.teacher)
        response = self.client.get('/dashboard/')
        self.assertContains(response, 'data-ack-modal="terms"')
        ack = self.client.post('/platform-texts/ack/', {'kind': 'terms'})
        self.assertEqual(ack.status_code, 200)
        self.assertTrue(TextAcknowledgement.objects.filter(
            user=self.teacher, kind='terms', version=1).exists())
        response = self.client.get('/dashboard/')
        self.assertNotContains(response, 'data-ack-modal="terms"')

    def test_announcement_modal_after_superadmin_edits(self):
        texts = PlatformText.get_solo()
        self.client.force_login(self.superadmin)
        response = self.client.post('/platform-texts/', {
            'announcement_title': 'Yangi e’lon',
            'announcement_body': 'Ertaga imtihonlar jadvali yangilanadi!',
            'terms_body': texts.terms_body,
            'privacy_body': texts.privacy_body,
        })
        self.assertEqual(response.status_code, 302)
        texts.refresh_from_db()
        self.assertEqual(texts.announcement_version, 2)
        self.client.force_login(self.teacher)
        response = self.client.get('/dashboard/')
        self.assertContains(response, 'Yangi e’lon')
        self.assertContains(response, 'data-ack-modal="announcement"')
        self.client.post('/platform-texts/ack/', {'kind': 'announcement'})
        response = self.client.get('/dashboard/')
        self.assertNotContains(response, 'data-ack-modal="announcement"')

    def test_platform_texts_page_superadmin_only(self):
        self.client.force_login(self.teacher)
        response = self.client.get('/platform-texts/')
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.superadmin)
        response = self.client.get('/platform-texts/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Platforma matnlari')

    def test_login_page_has_terms_and_privacy_links(self):
        response = self.client.get('/login/')
        self.assertContains(response, 'data-open-terms="terms"')
        self.assertContains(response, 'data-open-terms="privacy"')
        self.assertContains(response, 'Platforma shartlari')

    def test_footer_has_no_year(self):
        self.client.force_login(self.teacher)
        response = self.client.get('/dashboard/')
        self.assertNotContains(response, '© 2026')
        self.client.logout()
        response = self.client.get('/login/')
        self.assertNotContains(response, '· 2026')
        response = self.client.get('/')
        self.assertNotContains(response, 'DUEL CITY · 2026')

    def test_ack_requires_login(self):
        response = self.client.post('/platform-texts/ack/', {'kind': 'terms'})
        self.assertEqual(response.status_code, 403)
