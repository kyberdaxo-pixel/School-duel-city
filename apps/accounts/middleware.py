from django.contrib.auth import logout

from .models import LoginSession


class TokenVersionMiddleware:
    """Invalidate revoked sessions and sessions from an older token version.

    LoginSession is checked as well as the session token version.  This is
    important when an administrator revokes one device without changing the
    user's password.  Django's SessionAuthenticationMiddleware handles the
    password hash itself.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            session_key = request.session.session_key
            login_session = None
            if session_key:
                login_session = LoginSession.objects.filter(
                    user=user, session_key=session_key
                ).first()
            if login_session and login_session.revoked_at is not None:
                logout(request)
            else:
                session_version = request.session.get('_token_version')
                if session_version is None:
                    # Sessions issued before this middleware was introduced get
                    # a marker once.  Django's authentication backend also
                    # verifies the session password hash on every request.
                    request.session['_token_version'] = user.token_version
                elif session_version != user.token_version:
                    logout(request)
        return self.get_response(request)
