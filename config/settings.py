"""Django settings for School Duel City.

All secrets and service keys are read from the environment (.env file).
The same code base runs against:
  * Supabase / any PostgreSQL  -> DATABASE_URL=postgresql://... (or
    SUPABASE_DB_URL) plus the optional SUPABASE_* API keys below;
  * a plain PostgreSQL server -> POSTGRES_HOST/PORT/DB/USER/PASSWORD;
  * local SQLite 3             -> DATABASE_URL=sqlite:///db.sqlite3 or
    DB_ENGINE=sqlite3.
"""
from pathlib import Path
from urllib.parse import unquote, urlparse, parse_qs
import os
import sys

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', 'django-insecure-school-duel-city-development-key')
DEBUG = os.environ.get('DEBUG', '1').lower() in {'1', 'true', 'yes'}
_default_hosts = '*' if DEBUG else 'localhost,127.0.0.1'
ALLOWED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', _default_hosts).split(',') if h.strip()]
if '.vercel.app' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('.vercel.app')  # Vercel preview/production subdomains

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'apps.core',
    'apps.accounts',
    'apps.schools',
    'apps.exams',
    'apps.duels',
    'apps.reports',
    'apps.billing',
    'apps.audit',
    'apps.telegram_bot',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'apps.core.middleware.PresenceMiddleware',
    'apps.accounts.middleware.TokenVersionMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'apps.core.middleware.PreviewExceptionMiddleware',
]
# Arena and similar preview environments embed the app in an iframe.  Do not
# send a framing denial header in development; production keeps DENY.
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [BASE_DIR / 'templates'],
    'APP_DIRS': True,
    'OPTIONS': {
        'context_processors': [
            'django.template.context_processors.request',
            'django.contrib.auth.context_processors.auth',
            'django.contrib.messages.context_processors.messages',
            'apps.core.context_processors.platform_context',
        ],
    },
}]
WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'


def _database_from_url(url):
    parsed = urlparse(url)
    if parsed.scheme == 'sqlite':
        # sqlite:///db.sqlite3 (relative) or sqlite:////abs/path (absolute)
        name = parsed.path.lstrip('/')
        if url.startswith('sqlite:////'):
            name = '/' + name
        return {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': name or str(BASE_DIR / 'db.sqlite3'),
        }
    if parsed.scheme not in {'postgres', 'postgresql', 'postgresql+psycopg'}:
        raise ValueError('DATABASE_URL must be a PostgreSQL or sqlite URL')
    query = parse_qs(parsed.query)
    host = query.get('host', [parsed.hostname or '127.0.0.1'])[0]
    options = {'connect_timeout': 10, 'prepare_threshold': None}
    sslmode = query.get('sslmode', [None])[0] or os.environ.get('DB_SSLMODE', '')
    if not sslmode and ('supabase' in host or 'pooler' in host):
        sslmode = 'require'  # Supabase always requires TLS
    if sslmode:
        options['sslmode'] = sslmode
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': unquote(parsed.path.lstrip('/')),
        'USER': unquote(parsed.username or 'postgres'),
        'PASSWORD': unquote(parsed.password or ''),
        'HOST': host,
        'PORT': str(query.get('port', [parsed.port or 5432])[0]),
        'CONN_MAX_AGE': 0 if os.environ.get('VERCEL') else 60,
        'OPTIONS': options,
    }


# Supabase is plain PostgreSQL: SUPABASE_DB_URL is accepted as an alias so a
# Supabase connection string can be pasted without renaming the variable.
_database_url = os.environ.get('DATABASE_URL') or os.environ.get('SUPABASE_DB_URL')
if _database_url:
    DATABASES = {'default': _database_from_url(_database_url)}
elif os.environ.get('DB_ENGINE', 'postgresql') == 'sqlite3':
    # Explicit escape hatch for tests only; production never selects this by default.
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.environ.get('SQLITE_PATH', str(BASE_DIR / 'db.sqlite3')),
    }}
else:
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('POSTGRES_DB', 'school_duel_city'),
        'USER': os.environ.get('POSTGRES_USER', 'postgres'),
        'PASSWORD': os.environ.get('POSTGRES_PASSWORD', ''),
        'HOST': os.environ.get('POSTGRES_HOST', '127.0.0.1'),
        'PORT': os.environ.get('POSTGRES_PORT', '5432'),
        'CONN_MAX_AGE': 0 if os.environ.get('VERCEL') else 60,
        'OPTIONS': {'connect_timeout': 10, 'prepare_threshold': None,
                    **({'sslmode': os.environ.get('DB_SSLMODE')} if os.environ.get('DB_SSLMODE') else {})},
    }}

AUTH_USER_MODEL = 'accounts.User'
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'uz'
TIME_ZONE = 'Asia/Tashkent'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
X_FRAME_OPTIONS = 'DENY'
if DEBUG:
    MIDDLEWARE = [item for item in MIDDLEWARE if item != 'django.middleware.clickjacking.XFrameOptionsMiddleware']

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'dashboard'
LOGOUT_REDIRECT_URL = 'login'

EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@school-duel-city.local')
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'

if not DEBUG:
    SECURE_SSL_REDIRECT = os.environ.get('SECURE_SSL_REDIRECT', '0') == '1'
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# ---------------------------------------------------------------------------
# Supabase (optional API credentials; the database itself is reached through
# DATABASE_URL / SUPABASE_DB_URL above, which is a standard PostgreSQL URL
# from the Supabase dashboard: Settings -> Database -> Connection string).
SUPABASE_URL = os.environ.get('SUPABASE_URL', '')
SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY', '')
SUPABASE_SERVICE_ROLE_KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY', '')

# ---------------------------------------------------------------------------
# Telegram bot.  All values come from .env; the bot stays completely off
# unless a token is configured.  When Django is started locally with
# `python manage.py runserver`, the bot polling/scheduler threads are
# started automatically in the same process (see apps.telegram_bot).
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
TELEGRAM_ENABLED = os.environ.get(
    'TELEGRAM_ENABLED', '1' if TELEGRAM_BOT_TOKEN else '0',
).lower() in {'1', 'true', 'yes'}
TELEGRAM_ADMIN_CHAT_ID = os.environ.get('TELEGRAM_ADMIN_CHAT_ID', '')
TELEGRAM_DIRECTOR_CHAT_ID = os.environ.get('TELEGRAM_DIRECTOR_CHAT_ID', '')
TELEGRAM_TEACHER_CHAT_ID = os.environ.get('TELEGRAM_TEACHER_CHAT_ID', '')
TELEGRAM_STUDENT_CHAT_ID = os.environ.get('TELEGRAM_STUDENT_CHAT_ID', '')
# Seconds between background scans.  The admin growth scan runs hourly by
# default, as requested; role reports use the same hourly tick by default.
TELEGRAM_ADMIN_SCAN_INTERVAL = int(os.environ.get('TELEGRAM_ADMIN_SCAN_INTERVAL', '3600'))
TELEGRAM_REPORT_INTERVAL = int(os.environ.get('TELEGRAM_REPORT_INTERVAL', '3600'))
TELEGRAM_STUDENT_INTERVAL = int(os.environ.get('TELEGRAM_STUDENT_INTERVAL', '3600'))
TELEGRAM_POLL_TIMEOUT = int(os.environ.get('TELEGRAM_POLL_TIMEOUT', '20'))

TELEGRAM_WEBHOOK_SECRET = os.environ.get('TELEGRAM_WEBHOOK_SECRET', '')
TELEGRAM_WEBHOOK_URL = os.environ.get('TELEGRAM_WEBHOOK_URL', '')
CRON_SECRET = os.environ.get('CRON_SECRET', '')
# Vercel/serverless: apply migrations on first request (see api/index.py).
AUTO_MIGRATE = os.environ.get('AUTO_MIGRATE', '').lower() in {'1', 'true', 'yes'}
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get('CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]
if 'https://*.vercel.app' not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append('https://*.vercel.app')

# Keep the development preview usable on Arena's proxy hosts while allowing a
# strict host list in production.
if DEBUG and '*' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('*')
