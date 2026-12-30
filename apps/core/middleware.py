from django.conf import settings
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404
from django.shortcuts import render


class PreviewExceptionMiddleware:
    """Render branded error pages without changing HTTP semantics.

    URL resolver 404s and exceptions raised by views take slightly different
    paths through Django.  Handle both paths here so previews never expose a
    technical error page or lose the platform footer.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # JSON, PDF, downloads and other non-HTML responses must remain
        # untouched.  Explicit HTML error responses get the same branding as
        # resolver-generated errors.
        if response.status_code in (403, 404, 500) and 'text/html' in response.get('Content-Type', ''):
            template = {403: '403.html', 404: '404.html', 500: '500.html'}[response.status_code]
            return render(request, template, status=response.status_code)
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, Http404):
            return render(request, '404.html', status=404)
        if isinstance(exception, PermissionDenied):
            return render(request, '403.html', status=403)
        if isinstance(exception, SuspiciousOperation):
            return None
        # In DEBUG the default technical 500 page is useful to developers but
        # not in the embedded preview.  Production continues to Django's
        # handler500, which uses the same branded template.
        if settings.DEBUG and isinstance(exception, Exception):
            return render(request, '500.html', status=500)
        return None


class PresenceMiddleware:
    """Track last_seen_at (throttled to once a minute) for online status."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'user', None)
        if user is not None and getattr(user, 'is_authenticated', False):
            try:
                import time
                now_ts = int(time.time())
                last = request.session.get('presence_ts', 0)
                if now_ts - last >= 60:
                    request.session['presence_ts'] = now_ts
                    from django.utils import timezone
                    user.__class__.objects.filter(pk=user.pk).update(last_seen_at=timezone.now())
            except Exception:
                pass
        return response
