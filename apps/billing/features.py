"""Tariff (plan) feature gating — Stage 8.

Every school carries a ``tariff`` (pilot_free / base / premium / unlimited,
kept in sync with its latest Subscription). Non-superadmin functionality is
unlocked cumulatively per tariff:

* pilot_free — basic daily use (profile, exams, attendance, results)
* base       — + announcements, Top Users, Telegram bot, Excel import,
               enrollments/parent links, exports, weak topics, teacher test,
               absence excuses, detailed attempt analysis, invitations
* premium    — + 2FA & session management, academic-year operations,
               auto-tests, question-bank PDFs, certificates, Duel City,
               1v1 duels, join-by-code
* unlimited  — + awards/emoji layer, unlimited everything

Superadmin always sees everything. Staff users without a school (finance /
moderator / support) pass user-level checks; school-bound actions (duel
moderation etc.) additionally check the related school's tariff inside the
view. Schools that predate tariffs (no Subscription rows) fall back to the
``base`` tariff so nobody is locked out of daily work.
"""
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone

PLAN_LEVELS = {'pilot_free': 0, 'base': 1, 'premium': 2, 'unlimited': 3}
PLAN_LABELS = {
    'pilot_free': 'Pilot Free', 'base': 'Baza',
    'premium': 'Premium', 'unlimited': 'Unlimited',
}
_LEGACY_ALIASES = {
    'pilot': 'pilot_free', 'free': 'pilot_free', 'trial': 'pilot_free',
    'basic': 'base', 'standard': 'base',
    'pro': 'premium',
    'enterprise': 'unlimited', 'corporate': 'unlimited',
}

FEATURE_MIN_LEVEL = {
    # --- base and above -------------------------------------------------
    'announcements': 1,
    'top_users': 1,
    'telegram_bot': 1,
    'excel_import': 1,
    'enrollments': 1,
    'change_requests': 1,
    'exports': 1,
    'weak_topics': 1,
    'teacher_test': 1,
    'absence': 1,
    'parent_exams': 1,
    'detailed_analysis': 1,
    'invitations': 1,
    'audit_school': 1,
    # --- premium and above ----------------------------------------------
    'two_factor': 2,
    'sessions_admin': 2,
    'academic_ops': 2,
    'auto_test': 2,
    'bank_pdf': 2,
    'certificates': 2,
    'duel_city': 2,
    'duel_city_create': 2,
    'duel_1v1': 2,
    'join_by_code': 2,
    'duel_moderation': 2,
    # --- unlimited only --------------------------------------------------
    'awards_layer': 3,
    'unlimited_slots': 3,
}

FEATURE_LABELS = {
    'announcements': 'E’lonlar',
    'top_users': 'Top Users reytingi',
    'telegram_bot': 'Telegram bot',
    'excel_import': 'Excel import',
    'enrollments': 'Qabul va ota-ona bog‘lash',
    'change_requests': 'O‘zgarish so‘rovlari',
    'exports': 'XLSX/PDF eksport',
    'weak_topics': 'Zaif mavzular paneli',
    'teacher_test': 'Mening testim',
    'absence': 'Uzrli sabab (absence)',
    'parent_exams': 'Ota-ona uchun imtihonlar ro‘yxati',
    'detailed_analysis': 'Batafsil xato tahlili',
    'invitations': 'Taklif yuborish',
    'audit_school': 'Maktab loglari',
    'two_factor': '2FA himoyasi',
    'sessions_admin': 'Sessiyalar boshqaruvi',
    'academic_ops': 'O‘quv yili / sinf ko‘tarish / bitiruvchilar',
    'auto_test': 'Avto-test yaratish',
    'bank_pdf': 'Savollar banki (PDF)',
    'certificates': 'Sertifikat berish',
    'duel_city': 'Duel City',
    'duel_city_create': 'Duel City yaratish',
    'duel_1v1': '1v1 duel',
    'join_by_code': 'Imtihon kodini kiritish',
    'duel_moderation': 'Duel natijalari va apellyatsiyalar',
    'awards_layer': 'Mukofot/emoji qatlami',
    'unlimited_slots': 'Cheklovsiz imkoniyatlar',
}

ALL_FEATURES = frozenset(FEATURE_MIN_LEVEL)


def normalize_plan(value):
    value = (value or '').strip().lower()
    if value in PLAN_LEVELS:
        return value
    return _LEGACY_ALIASES.get(value, '')


def plan_level(plan):
    return PLAN_LEVELS.get(normalize_plan(plan), 0)


def plan_label(plan):
    return PLAN_LABELS.get(normalize_plan(plan), 'Baza')


def school_plan(school):
    """Effective tariff key for a school.

    Schools with at least one Subscription use their denormalized
    ``tariff`` field (synced on subscription create/verify and on school
    edit). Legacy schools without any subscription fall back to ``base``
    so existing users keep their daily features.
    """
    if school is None:
        return None
    tariff = normalize_plan(getattr(school, 'tariff', ''))
    try:
        has_subs = school.subscriptions.exists()
    except Exception:
        has_subs = False
    if has_subs:
        if tariff:
            return tariff
        latest = school.subscriptions.first()
        if latest is not None:
            return normalize_plan(latest.plan) or 'base'
        return 'base'
    return 'base'


def school_level(school):
    return plan_level(school_plan(school))


def school_has_feature(school, feature):
    if school is None:
        return True
    min_level = FEATURE_MIN_LEVEL.get(feature)
    if min_level is None:
        return True
    return school_level(school) >= min_level


def user_plan(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return None
    if user.is_superuser:
        return 'unlimited'
    school = getattr(user, 'school', None)
    if school is None:
        return None
    return school_plan(school)


def user_has_feature(user, feature, school=None):
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    min_level = FEATURE_MIN_LEVEL.get(feature)
    if min_level is None:
        return True
    effective_school = school if school is not None else getattr(user, 'school', None)
    if effective_school is None:
        # Staff / school-less accounts are not tariff-bound at user level;
        # school-scoped checks happen inside the relevant views.
        return True
    return school_level(effective_school) >= min_level


def features_for_user(user):
    """Set of enabled feature keys (for templates / context)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return frozenset()
    if user.is_superuser:
        return ALL_FEATURES
    school = getattr(user, 'school', None)
    if school is None:
        return ALL_FEATURES
    level = school_level(school)
    return frozenset(k for k, lvl in FEATURE_MIN_LEVEL.items() if level >= lvl)


def locked_message(user, feature):
    label = FEATURE_LABELS.get(feature, feature)
    current = plan_label(user_plan(user) or 'pilot_free')
    return (f'«{label}» funksiyasi sizning ({current}) tarifingizda yo‘q. '
            'Yuqori tarifga o‘tish uchun maktab direktori yoki moliya bo‘limiga murojaat qiling.')


def feature_required(feature, api=False):
    """Decorator: block users whose tariff lacks ``feature``."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not user_has_feature(request.user, feature):
                msg = locked_message(request.user, feature)
                if api:
                    return JsonResponse({'ok': False, 'error': msg, 'locked': True}, status=403)
                messages.error(request, msg)
                return redirect('dashboard')
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def grant_tariff(school, plan):
    """Set a school's tariff and ensure a matching Subscription exists.

    Used by school create/edit flows and by tests.
    """
    from apps.billing.models import Subscription
    plan = normalize_plan(plan) or 'base'
    changed = []
    if getattr(school, 'tariff', '') != plan:
        school.tariff = plan
        changed.append('tariff')
    if changed:
        school.save(update_fields=changed + (['updated_at'] if hasattr(school, 'updated_at') else []))
    now = timezone.now()
    latest = school.subscriptions.first()
    if latest is None:
        Subscription.objects.create(
            school=school, plan=plan, status=Subscription.Status.PAID,
            base_price=0, student_count=0,
            starts_at=now, ends_at=now + timedelta(days=365))
    elif latest.plan != plan:
        latest.plan = plan
        latest.save(update_fields=['plan'])
    return plan


def sync_school_subscription(school):
    """Ensure the school has a Subscription matching its ``tariff`` field."""
    return grant_tariff(school, getattr(school, 'tariff', '') or 'pilot_free')
