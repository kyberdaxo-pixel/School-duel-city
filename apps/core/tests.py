from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase, override_settings

from .middleware import PreviewExceptionMiddleware
from apps.accounts.models import User
from apps.schools.models import School


class PublicHomeTests(TestCase):
    def test_home_has_public_data_and_login_button(self):
        school = School.objects.create(name='Public Demo School', code='PUBLIC-DEMO')
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(school.name, content)
        self.assertIn('class="public-topbar"', content)
        self.assertIn('class="public-nav"', content)
        self.assertIn('href="/login/"', content)
        self.assertIn('Kirish', content)
        self.assertNotIn('name="username"', content)

    def test_authenticated_user_is_redirected_to_dashboard(self):
        school = School.objects.create(name='Home User School', code='HOME-USER')
        user = User.objects.create_user(
            username='home_user', password='Test12345!', role='student', school=school,
        )
        self.client.force_login(user)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/dashboard/')


class BrandedErrorTests(TestCase):
    def test_debug_exception_uses_branded_500_without_internal_details(self):
        request = RequestFactory().get('/broken/')
        request.user = AnonymousUser()
        middleware = PreviewExceptionMiddleware(lambda request: None)
        with override_settings(DEBUG=True):
            response = middleware.process_exception(request, RuntimeError('internal-secret'))
        self.assertEqual(response.status_code, 500)
        content = response.content.decode()
        self.assertIn('Developed by Xalilulloh', content)
        self.assertNotIn('internal-secret', content)

    def test_html_404_response_is_replaced_with_branded_page(self):
        from django.http import HttpResponseNotFound

        request = RequestFactory().get('/missing/')
        request.user = AnonymousUser()
        middleware = PreviewExceptionMiddleware(lambda request: HttpResponseNotFound('missing'))
        response = middleware(request)
        self.assertEqual(response.status_code, 404)
        self.assertIn('Developed by Xalilulloh', response.content.decode())
