"""Monthly cleanup of old exams: backup -> remind -> delete.

Safety flow (Stage 5):
1. Finished exams older than 30 days are collected.
2. BEFORE anything is deleted, a full-platform backup (PDF + XLSX with
   every exam, question and result) is sent by the bot to every active
   backup channel/group where the bot is admin.
3. If backup is required (default) and sending fails everywhere (no
   channel configured, internet/Telegram problem, build error), the
   deletion is ABORTED — data stays untouched — and a report is sent
   to the superadmin(s).
4. Only after a successful backup are people reminded and the old
   exams deleted from the DB.
"""
import logging
import os
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.exams.models import Exam, Question

logger = logging.getLogger(__name__)

RETENTION_DAYS = 30
CLEANUP_INTERVAL_DAYS = 20


def _site_base():
    url = (os.environ.get('SITE_URL') or '').rstrip('/')
    if url:
        return url
    webhook = (os.environ.get('TELEGRAM_WEBHOOK_URL') or '').rstrip('/')
    if webhook:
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
        .annotate(has_questions=Exists(Question.objects.filter(exam=OuterRef('pk'))))
        .filter(has_questions=True)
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


def _reminder_text(exams_count, questions_count, backup_sent=False):
    text = (
        "🧹 <b>Eski imtihonlar tozalanmoqda</b>\n\n"
        f"Oxirgi {RETENTION_DAYS} kundan eski <b>{exams_count} ta imtihonning savollari</b> "
        f"(<b>{questions_count} ta savol</b>) o‘chiriladi.\n\n"
        "📌 <b>Natijalar, foizlar va ballar saqlanib qoladi</b> — ular o‘chirilmaydi.\n\n"
        "⚠️ Savollarni yo‘qotmaslik uchun <b>1 tugma bilan PDFda yuklab oling</b>:\n"
        f"{bank_pdf_url()}\n"
    )
    if backup_sent:
        text += "\n📦 To‘liq platforma zaxirasi (PDF + XLSX) admin kanaliga yuborildi.\n"
    text += "\nSavol banki yangilanib turadi, natijalar tarixi esa qolaveradi."
    return text


def _backup_required():
    try:
        from apps.telegram_bot.models import TelegramBotSettings
        return bool(TelegramBotSettings.get_solo().require_backup)
    except Exception:
        return True


def _active_backup_targets():
    try:
        from apps.telegram_bot.models import TelegramBackupTarget
        return list(TelegramBackupTarget.objects.filter(is_active=True).order_by('id'))
    except Exception:
        return []


def _report_to_superadmins(text):
    """Send a safety report to every linked superadmin (bot personal chat)."""
    sent = 0
    try:
        from apps.telegram_bot import client as tg_client
        from apps.telegram_bot.services import admin_recipients
        for chat_id in admin_recipients():
            try:
                if tg_client.send_message(chat_id, text):
                    sent += 1
            except Exception:
                pass
    except Exception:
        logger.warning('Superadmin report failed', exc_info=True)
    return sent


def _send_backup_to_targets(targets, expiring_count):
    """Build full-platform backup and send PDF+XLSX to every target.

    Returns (ok_count, failed_labels list, error_text).
    """
    from apps.exams.backup import (backup_filenames, build_platform_backup_pdf,
                                   build_platform_backup_xlsx, platform_counts)
    from apps.telegram_bot import client as tg_client

    counts = platform_counts()
    pdf_bytes = build_platform_backup_pdf()
    xlsx_bytes = build_platform_backup_xlsx()
    pdf_name, xlsx_name = backup_filenames()
    caption = (
        "📦 <b>School Duel City — platforma zaxirasi</b>\n"
        f"📝 Imtihonlar: {counts['exams']} ta · ❓ Savollar: {counts['questions']} ta · "
        f"🏆 Natijalar: {counts['results']} ta\n"
        f"🧹 Ushbu tozalashda o‘chiriladigan eski imtihonlar: {expiring_count} ta"
    )
    ok, failed = 0, []
    for target in targets:
        label = target.title or target.chat_id
        try:
            sent_pdf = tg_client.send_document(target.chat_id, pdf_bytes, pdf_name, caption=caption)
            sent_xlsx = tg_client.send_document(target.chat_id, xlsx_bytes, xlsx_name, caption=caption)
        except Exception as exc:  # pragma: no cover - client already swallows errors
            sent_pdf = sent_xlsx = False
            logger.warning('Backup send to %s failed: %s', label, exc)
        if sent_pdf and sent_xlsx:
            ok += 1
        else:
            failed.append(label)
    return ok, failed, ''


def _clean_junk_logs():
    """Delete unnecessary logs older than the retention window.

    Covers: exam events (tab switches etc.), audit-log entries (hash
    chain is re-anchored afterwards so verification still passes),
    stale telegram login/backup steps and expired sessions.
    Returns the total number of deleted rows.
    """
    now = timezone.now()
    cutoff = now - timedelta(days=RETENTION_DAYS)
    total = 0

    from apps.exams.models import ExamEvent
    qs = ExamEvent.objects.filter(created_at__lt=cutoff)
    total += qs.count()
    qs.delete()

    from apps.telegram_bot.models import BackupTargetStep, TelegramLoginStep
    stale = now - timedelta(days=1)
    for model in (TelegramLoginStep, BackupTargetStep):
        qs = model.objects.filter(updated_at__lt=stale)
        total += qs.count()
        qs.delete()

    try:
        from django.contrib.sessions.models import Session
        qs = Session.objects.filter(expire_date__lt=now)
        total += qs.count()
        qs.delete()
    except Exception:
        pass

    # Audit log: prune old head, then re-anchor the hash chain.
    try:
        from apps.audit.models import AuditLog
        from apps.audit.services import _entry_from_log, _hash_entry
        old_count = AuditLog.objects.filter(created_at__lt=cutoff).count()
        if old_count:
            with transaction.atomic():
                remaining = list(
                    AuditLog.objects.order_by('id').select_for_update()
                )
                kept = [log for log in remaining if log.created_at >= cutoff]
                AuditLog.objects.filter(created_at__lt=cutoff).delete()
                previous_hash = ''
                for log in kept:
                    entry = _entry_from_log(log)
                    entry['previous_hash'] = previous_hash
                    new_hash = _hash_entry(entry)
                    if log.previous_hash != previous_hash or log.hash != new_hash:
                        log.previous_hash = previous_hash
                        log.hash = new_hash
                        log.save(update_fields=['previous_hash', 'hash'])
                    previous_hash = log.hash
            total += old_count
    except Exception:
        logger.warning('Audit log pruning failed', exc_info=True)
    return total


def run_monthly_cleanup(send_reminders=True, require_backup=None):
    """Backup (if required) -> remind -> delete old exams.

    Returns a stats dict; when the backup gate blocks deletion the dict
    has ``aborted=True`` and a ``reason`` (``no_targets`` / ``send_failed``
    / ``build_failed``) and NO rows are deleted.
    """
    exams = list(old_exams_qs())
    base = {
        'exams': 0, 'questions': 0, 'reminded': 0, 'deleted': False,
        'aborted': False, 'reason': '', 'backup_sent': 0, 'backup_failed': [],
        'reported': 0, 'results_kept': 0, 'logs_cleaned': 0,
    }
    if not exams:
        return base
    questions_count = sum(e.questions.count() for e in exams)
    required = _backup_required() if require_backup is None else bool(require_backup)

    # --- Stage 1: mandatory pre-delete backup -------------------------------
    backup_sent = 0
    if required:
        targets = _active_backup_targets()
        if not targets:
            base.update({
                'exams': len(exams), 'questions': questions_count,
                'aborted': True, 'reason': 'no_targets',
            })
            base['reported'] = _report_to_superadmins(
                "⚠️ <b>Tozalash TO‘XTATILDI — ma’lumotlar o‘chirilmaydi!</b>\n\n"
                f"🧹 O‘chirilishi kerak edi: {len(exams)} ta imtihon ({questions_count} ta savol).\n"
                "📦 Lekin zaxira yuboriladigan kanal/guruh SOZLANMAGAN.\n\n"
                "🤖 Botdan: ⚙️ Sozlamalar → 📦 Zaxira kanallari → ➕ qo‘shish orqali "
                "kanal/guruhni (bot o‘sha yerda admin bo‘lishi kerak) belgilang. "
                "Keyin tozalash avtomatik davom etadi."
            )
            return base
        try:
            backup_sent, failed_labels, _err = _send_backup_to_targets(targets, len(exams))
        except Exception as exc:
            logger.warning('Backup build/send failed: %s', exc)
            base.update({
                'exams': len(exams), 'questions': questions_count,
                'aborted': True, 'reason': 'build_failed',
                'backup_failed': [t.title or t.chat_id for t in targets],
            })
            base['reported'] = _report_to_superadmins(
                "⚠️ <b>Tozalash TO‘XTATILDI — ma’lumotlar o‘chirilmaydi!</b>\n\n"
                f"🧹 O‘chirilishi kerak edi: {len(exams)} ta imtihon ({questions_count} ta savol).\n"
                f"📦 Zaxira fayllar yaratib/yuborib bo‘lmadi: {exc}\n\n"
                "Muammo bartaraf etilgach tozalash avtomatik qayta uriniladi. "
                "Hech qanday ma’lumot o‘chirilgani yo‘q."
            )
            return base
        base['backup_sent'] = backup_sent
        base['backup_failed'] = failed_labels
        if backup_sent == 0:
            base.update({
                'exams': len(exams), 'questions': questions_count,
                'aborted': True, 'reason': 'send_failed',
            })
            failed_text = ', '.join(failed_labels) or 'barcha kanallar'
            base['reported'] = _report_to_superadmins(
                "⚠️ <b>Tozalash TO‘XTATILDI — ma’lumotlar o‘chirilmaydi!</b>\n\n"
                f"🧹 O‘chirilishi kerak edi: {len(exams)} ta imtihon ({questions_count} ta savol).\n"
                f"📦 Zaxira hech bir kanalga yetib bormadi (internet/Telegram xatosi?): {failed_text}\n\n"
                "Bot o‘sha kanallarda admin ekanini va internet aloqasini tekshiring. "
                "Muammo hal bo‘lgach tozalash avtomatik qayta uriniladi."
            )
            return base

    # --- Stage 2: remind everyone -------------------------------------------
    reminded = 0
    if send_reminders:
        try:
            from apps.telegram_bot import client as tg_client
            text = _reminder_text(len(exams), questions_count, backup_sent=backup_sent > 0)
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

    # --- Stage 3: delete QUESTIONS + junk logs (results stay) ---------------
    from apps.exams.models import ExamAttempt
    ids = [e.pk for e in exams]
    results_kept = ExamAttempt.objects.filter(exam_id__in=ids).count()
    # Questions (options + per-question answers cascade); Exam rows,
    # attempts, scores and percentages are KEPT untouched.
    Question.objects.filter(exam_id__in=ids).delete()
    logs_cleaned = _clean_junk_logs()
    base.update({
        'exams': len(exams), 'questions': questions_count,
        'reminded': reminded, 'deleted': True,
        'results_kept': results_kept, 'logs_cleaned': logs_cleaned,
    })
    if required and backup_sent:
        failed_part = ''
        if base['backup_failed']:
            failed_part = f"\n⚠️ Ba'zi kanallarga yetib bormadi: {', '.join(base['backup_failed'])}"
        base['reported'] = _report_to_superadmins(
            "✅ <b>Oylik tozalash bajarildi</b>\n\n"
            f"📦 Zaxira (PDF + XLSX) {backup_sent} ta kanal/guruhga yuborildi.{failed_part}\n"
            f"🗑 Savollar o‘chirildi: {len(exams)} ta imtihondagi {questions_count} ta savol\n"
            f"📊 Natijalar saqlanib qoldi: {results_kept} ta urinish (bal/foiz)\n"
            f"🧹 Keraksiz loglar tozalandi: {logs_cleaned} ta yozuv\n"
            f"📩 Eslatma yuborildi: {reminded} ta foydalanuvchiga"
        )
    return base
