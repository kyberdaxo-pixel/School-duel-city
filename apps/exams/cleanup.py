"""Monthly cleanup of old exams: remind, allow PDF download, then delete.

Flow (user requirement):
1. Exams older than 30 days (finished ones) are collected.
2. Superadmin, school directors (school_admin) and teachers of affected
   schools are reminded via Telegram bot and told all questions can be
   downloaded as ONE PDF with one button on the site.
3. The exams (with questions/options/attempts) are deleted from the DB.
"""
import os
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from apps.exams.models import Exam

RETENTION_DAYS = 30
CLEANUP_INTERVAL_DAYS = 20


def _site_base():
    url = (os.environ.get('SITE_URL') or '').rstrip('/')
    if url:
        return url
    webhook = (os.environ.get('TELEGRAM_WEBHOOK_URL') or '').rstrip('/')
    if webhook:
        # .../telegram/webhook/ -> scheme://host
        parts = webhook.split('/')
        if len(parts) >= 3:
            return '/'.join(parts[:3])
    return 'https://schoolsduelcity.vercel.app'


def bank_pdf_url():
    return f"{_site_base()}/exams/bank.pdf/"


def old_exams_qs(now=None):
    """Finished exams older than the retention window."""
    now = now or timezone.now()
    cutoff = now - timedelta(days=RETENTION_DAYS)
    return (
        Exam.objects.exclude(status__in=[Exam.Status.DRAFT, Exam.Status.REVIEW])
        .filter(Q(ends_at__lt=cutoff) | Q(ends_at__isnull=True, created_at__lt=cutoff))
        .select_related('school', 'subject')
    )


def cleanup_recipients(exams):
    """Unique users to remind: superadmins + directors + teachers."""
    from apps.accounts.models import User
    users = {}
    for user in User.objects.filter(is_superuser=True):
        users[user.pk] = user
    school_ids = {e.school_id for e in exams if e.school_id}
    creator_ids = {e.created_by_id for e in exams if e.created_by_id}
    related = User.objects.filter(
        Q(school_id__in=school_ids, role__in=['school_admin', 'teacher'])
        | Q(pk__in=creator_ids)
    )
    for user in related:
        users[user.pk] = user
    return list(users.values())


def _reminder_text(exams_count, questions_count):
    return (
        "🧹 <b>Eski imtihonlar tozalanmoqda</b>\n\n"
        f"Oxirgi {RETENTION_DAYS} kundan eski <b>{exams_count} ta imtihon</b> "
        f"(<b>{questions_count} ta savol</b>) bazadan o‘chiriladi.\n\n"
        "⚠️ Savollarni yo‘qotmaslik uchun <b>1 tugma bilan PDFda yuklab oling</b>:\n"
        f"{bank_pdf_url()}\n\n"
        "Keyin eski imtihonlar o‘chiriladi va savol banki yangilanib turadi."
    )


def run_monthly_cleanup(send_reminders=True):
    """Remind everyone, then delete old exams. Returns stats dict."""
    exams = list(old_exams_qs())
    if not exams:
        return {'exams': 0, 'questions': 0, 'reminded': 0, 'deleted': False}
    questions_count = sum(e.questions.count() for e in exams)
    reminded = 0
    if send_reminders:
        try:
            from apps.telegram_bot import client as tg_client
            text = _reminder_text(len(exams), questions_count)
            for user in cleanup_recipients(exams):
                chat_id = getattr(user, 'telegram_chat_id', None)
                if chat_id:
                    try:
                        if tg_client.send_message(chat_id, text):
                            reminded += 1
                    except Exception:
                        pass
        except Exception:
            pass
    ids = [e.pk for e in exams]
    Exam.objects.filter(pk__in=ids).delete()
    return {
        'exams': len(exams),
        'questions': questions_count,
        'reminded': reminded,
        'deleted': True,
    }
