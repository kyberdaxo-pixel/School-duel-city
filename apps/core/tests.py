from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, TestCase, override_settings

from .middleware import PreviewExceptionMiddleware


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
