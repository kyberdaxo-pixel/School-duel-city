"""Vercel serverless entrypoint (WSGI)."""
import logging
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

from django.core.wsgi import get_wsgi_application  # noqa: E402

logger = logging.getLogger(__name__)
_wsgi_app = get_wsgi_application()
_migrated = False


def _ensure_migrations():
    """Apply migrations once per cold start when AUTO_MIGRATE=1.

    Supabase/PostgreSQL serializes concurrent migrates with an advisory
    lock, so parallel cold starts are safe.
    """
    global _migrated
    if _migrated:
        return
    _migrated = True
    if os.environ.get('AUTO_MIGRATE', '').lower() in {'1', 'true', 'yes'}:
        try:
            from django.core.management import call_command
            call_command('migrate', run_syncdb=True, verbosity=0, interactive=False)
        except Exception:
            logger.exception('AUTO_MIGRATE: migrate failed on cold start')


def app(environ, start_response):
    # TEMP-BOOTSTRAP: auto-migrate temporarily disabled during DB bootstrap
    pass
    return _wsgi_app(environ, start_response)
