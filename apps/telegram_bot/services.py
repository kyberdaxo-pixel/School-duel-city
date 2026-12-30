"""Role-based Telegram reports + polling/scheduler threads.

* Superadmin (``TELEGRAM_ADMIN_CHAT_ID``) receives an hourly platform scan:
  totals, growth vs the previous hour/day, and a chart image.
* Directors (``school_admin``) receive their school report.
* Teachers receive their class report (with a chart image).
* Students receive their own latest results.

A user's personal ``telegram_chat_id`` (profile field) always wins; the
``TELEGRAM_*_CHAT_ID`` environment values are fallbacks per role.
"""
import logging
import threading
from html import escape as _esc
import time
from datetime import timedelta

from django.conf import settings
from django.db.models import Count
from django.utils import timezone

from . import client
from .charts import bar_chart_png

logger = logging.getLogger(__name__)
_started = False
_lock = threading.Lock()


# --------------------------------------------------------------------------
# Recipients
# --------------------------------------------------------------------------

def role_fallback_chat_id(role):
    mapping = {
        'superadmin': getattr(settings, 'TELEGRAM_ADMIN_CHAT_ID', ''),
        'school_admin': getattr(settings, 'TELEGRAM_DIRECTOR_CHAT_ID', ''),
        'teacher': getattr(settings, 'TELEGRAM_TEACHER_CHAT_ID', ''),
        'student': getattr(settings, 'TELEGRAM_STUDENT_CHAT_ID', ''),
    }
    return mapping.get(role, '')


def resolve_chat_id(user=None, role=None):
    if user is not None:
        if getattr(user, 'telegram_chat_id', ''):
            return str(user.telegram_chat_id)
        role = role or user.role
    return role_fallback_chat_id(role)


def notify_user(user, text, photo=None, caption='', keyboard=None):
    # Tariff gate (Stage 8): the bot is a Base+ feature. Superadmins and
    # school-less staff pass; Pilot Free schools receive no bot messages.
    try:
        from apps.billing.features import user_has_feature
        if user is not None and not user_has_feature(user, 'telegram_bot'):
            return False
    except Exception:
        pass
    chat_id = resolve_chat_id(user)
    if not chat_id:
        return False
    if photo:
        return client.send_photo(chat_id, photo, caption or text[:900], reply_markup=keyboard)
    return client.send_message(chat_id, text, reply_markup=keyboard)


def notify_chat(chat_id, text, photo=None, caption='', keyboard=None):
    if not chat_id:
        return False
    if photo:
        return client.send_photo(chat_id, photo, caption or text[:900], reply_markup=keyboard)
    return client.send_message(chat_id, text, reply_markup=keyboard)


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------

def platform_snapshot():
    from apps.accounts.models import User
    from apps.exams.models import Exam, ExamAttempt
    from apps.schools.models import ClassGroup, School

    now = timezone.now()
    hour_ago, day_ago = now - timedelta(hours=1), now - timedelta(days=1)
    week_ago, prev_week_ago = now - timedelta(days=7), now - timedelta(days=14)

    def count(qs, **lookup):
        return qs.filter(**lookup).count()

    users = User.objects
    new_7d = count(users, created_at__gte=week_ago)
    prev_7d = count(users, created_at__gte=prev_week_ago, created_at__lt=week_ago)
    growth = ((new_7d - prev_7d) * 100 / prev_7d) if prev_7d else (100.0 if new_7d else 0.0)
    return {
        'schools': School.objects.filter(is_active=True).count(),
        'users': users.count(),
        'students': count(users, role='student'),
        'teachers': count(users, role='teacher'),
        'classes': ClassGroup.objects.filter(is_archived=False).count(),
        'exams': Exam.objects.count(),
        'attempts_today': ExamAttempt.objects.filter(submitted_at__date=now.date()).count(),
        'new_users_1h': count(users, created_at__gte=hour_ago),
        'new_users_24h': count(users, created_at__gte=day_ago),
        'new_users_7d': new_7d,
        'prev_users_7d': prev_7d,
        'growth_7d': round(growth, 1),
    }


def platform_chart():
    from apps.accounts.models import User
    today = timezone.localdate()
    items = []
    for offset in range(13, -1, -1):
        day = today - timedelta(days=offset)
        value = User.objects.filter(created_at__date=day).count()
        items.append((day.strftime('%d.%m'), value))
    return bar_chart_png('Platforma o‘sishi — yangi foydalanuvchilar (14 kun)', items)


def admin_recipients():
    # Every linked superadmin chat wins; the env fallback is used only when
    # no superadmin has logged in through the bot yet.
    from apps.accounts.models import User
    ids = []
    for user in User.objects.filter(is_superuser=True, is_active=True).exclude(telegram_chat_id=''):
        if str(user.telegram_chat_id) not in ids:
            ids.append(str(user.telegram_chat_id))
    if not ids:
        fallback = role_fallback_chat_id('superadmin')
        ids = [fallback] if fallback else []
    return ids


def admin_scan_text(snap=None):
    snap = snap or platform_snapshot()
    arrow = '▲' if snap['growth_7d'] >= 0 else '▼'
    now_text = timezone.localtime().strftime('%d.%m.%Y · %H:%M')
    return (
        '📊 <b>School Duel City — platforma skaneri</b>\n'
        f'🕐 {now_text}\n\n'
        f'🏫 Maktablar: <b>{snap["schools"]}</b>  ·  🏛 Sinflar: <b>{snap["classes"]}</b>\n'
        f'👥 Foydalanuvchilar: <b>{snap["users"]}</b>\n'
        f'🎓 O‘quvchilar: <b>{snap["students"]}</b>  ·  👨‍🏫 Ustozlar: <b>{snap["teachers"]}</b>\n'
        f'📝 Imtihonlar: <b>{snap["exams"]}</b>  ·  ✅ Bugungi topshirishlar: <b>{snap["attempts_today"]}</b>\n\n'
        f'🆕 Yangi: 1 soatda <b>{snap["new_users_1h"]}</b> · 24 soatda <b>{snap["new_users_24h"]}</b>\n'
        f'📈 So‘nggi 7 kun: <b>{snap["new_users_7d"]}</b> (oldingi hafta: {snap["prev_users_7d"]}) · O‘sish {arrow} <b>{snap["growth_7d"]}%</b>'
    )


def send_admin_scan(force=False):
    # Unless forced, the DB settings (bot menu) gate sending: enabled flag
    # plus the configured interval since the last successful scan.
    from .models import TelegramBotSettings
    settings_obj = TelegramBotSettings.get_solo()
    if not force and not settings_obj.scan_due():
        return False
    recipients = admin_recipients()
    if not recipients:
        return False
    snap = platform_snapshot()
    text = admin_scan_text(snap)
    chart = platform_chart()
    keyboard = {'inline_keyboard': [[
        {'text': '🔄 Yangilash', 'callback_data': 'report:admin'},
        {'text': '⚙️ Sozlamalar', 'callback_data': 'settings:open'},
    ]]}
    sent = False
    for chat_id in recipients:
        if notify_chat(chat_id, text, photo=chart, caption=text, keyboard=keyboard):
            sent = True
    if sent:
        settings_obj.last_scan_at = timezone.now()
        settings_obj.save(update_fields=['last_scan_at', 'updated_at'])
    return sent


def director_report_text(school):
    from apps.schools.services import attendance_summary, school_stats
    from apps.schools.services import class_report_data
    stats = school_stats(school)
    attendance = attendance_summary(school)
    rows = []
    for class_group in school.classes.filter(is_archived=False)[:30]:
        data = class_report_data(class_group)
        avg = round(sum(r['average'] for r in data) / len(data), 1) if data else 0
        rows.append((class_group.name, avg))
    text = (
        f'🏫 {_esc(school.name)} — direktor hisoboti\n'
        f"O‘quvchilar: {stats['students']} · Sinflar: {stats['classes']} · Imtihonlar: {stats['exams']}\n"
        f"O‘rtacha ball: {stats['average_score']} · Qatnashuv: {attendance['percent']}%"
    )
    chart = bar_chart_png(f'{school.name} — sinflar o‘rtacha (%)', rows, suffix='%', max_value=100) if rows else None
    return text, chart


def send_director_reports():
    from apps.accounts.models import User
    sent = 0
    directors = User.objects.filter(role='school_admin', school__isnull=False, is_active=True).select_related('school')
    for director in directors:
        text, chart = director_report_text(director.school)
        if notify_user(director, text, photo=chart, caption=text):
            sent += 1
    return sent


def teacher_report_text(teacher):
    from apps.schools.services import class_report_data, teacher_classes
    lines = [f'👩‍🏫 {_esc(teacher.display_name)} — sinflaringiz hisoboti']
    items = []
    for class_group in teacher_classes(teacher):
        data = class_report_data(class_group)
        avg = round(sum(r['average'] for r in data) / len(data), 1) if data else 0
        lines.append(f"• {class_group.name}: {len(data)} o‘quvchi · o‘rtacha {avg}%")
        items.append((class_group.name, avg))
    if not teacher_classes(teacher).exists():
        lines.append('Sizga hali sinf biriktirilmagan.')
    chart = bar_chart_png('Sinfingiz — o‘quvchilar o‘rtacha (%)', items, suffix='%', max_value=100) if items else None
    return '\n'.join(lines), chart


def send_teacher_reports():
    from apps.accounts.models import User
    sent = 0
    teachers = User.objects.filter(role='teacher', is_active=True)
    for teacher in teachers:
        text, chart = teacher_report_text(teacher)
        if notify_user(teacher, text, photo=chart, caption=text):
            sent += 1
    return sent


def student_result_text(student, since_hours=1):
    from apps.exams.models import ExamAttempt
    since = timezone.now() - timedelta(hours=since_hours)
    attempts = student.exam_attempts.filter(
        status__in=['submitted', 'auto_submitted'], submitted_at__gte=since,
    ).select_related('exam')[:10]
    if not attempts:
        return None
    lines = [f'🎓 {student.display_name} — yangi natijalaringiz:']
    for attempt in attempts:
        lines.append(f"• {_esc(attempt.exam.title)}: {attempt.score}/{attempt.max_score} ({attempt.percentage}%)")
    return '\n'.join(lines)


def send_student_results(since_hours=1):
    from apps.accounts.models import User
    sent = 0
    students = User.objects.filter(role='student', is_active=True)
    for student in students:
        text = student_result_text(student, since_hours=since_hours)
        if text and notify_user(student, text):
            sent += 1
    return sent


def send_all_reports(since_hours=1):
    summary = {}
    try:
        summary['admin'] = send_admin_scan()
    except Exception as exc:  # never let one report kill the scheduler
        logger.warning('Admin scan failed: %s', exc)
    try:
        summary['directors'] = send_director_reports()
    except Exception as exc:
        logger.warning('Director reports failed: %s', exc)
    try:
        summary['teachers'] = send_teacher_reports()
    except Exception as exc:
        logger.warning('Teacher reports failed: %s', exc)
    try:
        summary['students'] = send_student_results(since_hours=since_hours)
    except Exception as exc:
        logger.warning('Student results failed: %s', exc)
    return summary


def cron_tick():
    # Serverless cron entry: the admin scan is gated by the DB settings
    # (enabled + interval, editable from the bot menu); the other role
    # reports run on every ping.
    from .models import TelegramBotSettings
    st = TelegramBotSettings.get_solo()
    summary = {'settings': {'enabled': st.enabled, 'interval_minutes': st.interval_minutes}}
    try:
        summary['admin'] = send_admin_scan()
    except Exception as exc:
        logger.warning('Admin scan failed: %s', exc)
        summary['admin'] = False
    try:
        summary['directors'] = send_director_reports()
    except Exception as exc:
        logger.warning('Director reports failed: %s', exc)
        summary['directors'] = 0
    try:
        summary['teachers'] = send_teacher_reports()
    except Exception as exc:
        logger.warning('Teacher reports failed: %s', exc)
        summary['teachers'] = 0
    try:
        summary['students'] = send_student_results(since_hours=24)
    except Exception as exc:
        logger.warning('Student results failed: %s', exc)
        summary['students'] = 0
    # Stage 7 tick heartbeat: lets the superadmin health page show freshness.
    try:
        TelegramBotSettings.objects.filter(pk=st.pk).update(last_tick_at=timezone.now())
    except Exception:
        pass
    # Stage 7: exam reminders, subscription warnings, weekly parent digest,
    # weekly-ish top-10 post. Each is self-gated and best-effort.
    for _key, _fn in (
        ('exam_reminders', send_exam_reminders),
        ('subscription_reminders', send_subscription_reminders),
        ('parent_digest', send_weekly_parent_digest),
        ('weekly_top', send_weekly_top10),
    ):
        try:
            summary[_key] = _fn()
        except Exception as exc:
            logger.warning('%s failed: %s', _key, exc)
            summary[_key] = 0
    # Monthly cleanup: remind everyone, then delete 30+ day old exams.
    try:
        from datetime import timedelta
        from apps.exams.cleanup import CLEANUP_INTERVAL_DAYS, old_exams_qs, run_monthly_cleanup
        due = (
            st.last_cleanup_at is None
            or timezone.now() - st.last_cleanup_at >= timedelta(days=CLEANUP_INTERVAL_DAYS)
        )
        if due and old_exams_qs().exists():
            stats = run_monthly_cleanup(send_reminders=True)
            if not stats.get('aborted'):
                TelegramBotSettings.objects.filter(pk=st.pk).update(last_cleanup_at=timezone.now())
            summary['cleanup'] = stats
        else:
            summary['cleanup'] = {'skipped': True}
    except Exception as exc:
        logger.warning('Monthly cleanup failed: %s', exc)
        summary['cleanup'] = {'error': str(exc)}
    return summary


# --------------------------------------------------------------------------
# Bot commands, login flow and role menus (HTML + inline keyboards)
# --------------------------------------------------------------------------

HELP_TEXT = (
    '🤖 <b>School Duel City bot</b>\n\n'
    '/menyu — rolingiz menyusi\n'
    '/hisobot — rolingizga mos hisobot (diagramma bilan)\n'
    '/sinfim — ustozlar uchun sinflar\n'
    '/natija — natijalar\n'
    '/platforma — superadmin: platforma skaneri\n'
    '/sozlamalar — superadmin: bot sozlamalari\n'
    '/imtihonlar — so‘nggi imtihonlar ro‘yxati\n'
    '/savollar — savollar banki va PDF yuklash havolasi\n'
    '/tozalash — superadmin: eski imtihonlarni o‘chirish (PDF eslatma bilan)\n'
    '/zaxira — superadmin: zaxira kanallari ro‘yxati\n'
    '/zaxira_add @kanal — superadmin: zaxira kanali qo‘shish\n'
    '/logout — botdan chiqish\n'
    '/help — yordam'
)

GUEST_TEXT = (
    '👋 <b>School Duel City</b> botiga xush kelibsiz!\n\n'
    'Botdan to‘liq foydalanish uchun platformadagi '
    '<b>loginingiz</b> va <b>parolingiz</b> bilan kiring.\n\n'
    '👤 <b>1-qadam:</b> loginingizni yozing\n'
    '<i>Misol: superadmin</i>'
)

CANCEL_KEYBOARD = {'inline_keyboard': [[{'text': '❌ Bekor qilish', 'callback_data': 'login:cancel'}]]}

ROLE_EMOJI = {
    'superadmin': '👑',
    'school_admin': '🏫',
    'teacher': '👨‍🏫',
    'student': '🎓',
    'parent': '👪',
    'finance_admin': '💰',
    'moderator': '🛡',
    'support_agent': '🎧',
}


def esc(value):
    return _esc(str(value))


def user_by_chat_id(chat_id):
    from apps.accounts.models import User
    return User.objects.filter(telegram_chat_id=str(chat_id), is_active=True).first()


def _btn(text, data):
    return {'text': text, 'callback_data': data}


def role_keyboard(user):
    rows = []
    if user.is_superuser or user.role == 'superadmin':
        rows.append([_btn('📊 Platforma hisoboti', 'report:admin')])
        rows.append([_btn('🔄 Hozir skanerlash', 'scan:now'), _btn('⚙️ Sozlamalar', 'settings:open')])
        rows.append([_btn('📚 Savollar banki (PDF)', 'bank:info'), _btn('🧹 Tozalash', 'cleanup:run')])
    elif user.role == 'school_admin':
        rows.append([_btn('🏫 Maktabim hisoboti', 'report:school')])
        rows.append([_btn('📚 Savollar banki (PDF)', 'bank:info')])
    elif user.role == 'teacher':
        rows.append([_btn('👨‍🏫 Sinfim hisoboti', 'report:class')])
        rows.append([_btn('📚 Savollar banki (PDF)', 'bank:info')])
    elif user.role == 'student':
        rows.append([_btn('🎓 Mening natijalarim', 'report:my')])
        rows.append([_btn('🏆 Mening reytingim', 'report:my')])
    elif user.role == 'parent':
        rows.append([_btn('👶 Farzandlarim natijasi', 'report:children')])
    elif user.role == 'finance_admin':
        rows.append([_btn('💰 Moliya hisoboti', 'report:finance')])
    else:
        rows.append([_btn('📊 Umumiy ma’lumot', 'report:general')])
    rows.append([_btn('⌨️ Buyruqlar ro‘yxati', 'menu:help')])
    return {'inline_keyboard': rows}


def welcome_text(user):
    school_line = f'\n🏫 {esc(user.school.name)}' if user.school_id else ''
    return (
        f"{ROLE_EMOJI.get(user.role, '👤')} <b>{esc(user.display_name)}</b> — {esc(user.get_role_display())}{school_line}\n\n"
        'Xush kelibsiz! 🎉\nKerakli bo‘limni menyudan tanlang 👇\n\n'
        '⚡ Tezkor buyruqlar: /hisobot · /imtihonlar · /savollar · /menyu · /help'
    )


def _start_login(chat_id):
    from .models import TelegramLoginStep
    TelegramLoginStep.objects.update_or_create(
        chat_id=str(chat_id),
        defaults={'step': TelegramLoginStep.STEP_LOGIN, 'username': '', 'attempts': 0},
    )
    client.send_message(chat_id, GUEST_TEXT, reply_markup=CANCEL_KEYBOARD)


def _clear_step(chat_id):
    from .models import TelegramLoginStep
    TelegramLoginStep.objects.filter(chat_id=str(chat_id)).delete()


def _step_exists(chat_id):
    from .models import TelegramLoginStep
    return TelegramLoginStep.objects.filter(chat_id=str(chat_id)).exists()


def _handle_login_step(chat_id, text, from_user=None):
    # Consume a plain-text message as login input. True if handled.
    from .models import TelegramLoginStep
    step = TelegramLoginStep.objects.filter(chat_id=str(chat_id)).first()
    if step is None:
        return False
    if not step.is_fresh():
        step.delete()
        return False
    if step.step == TelegramLoginStep.STEP_LOGIN:
        step.username = text.strip()[:150]
        step.step = TelegramLoginStep.STEP_PASSWORD
        step.save(update_fields=['username', 'step', 'updated_at'])
        client.send_message(
            chat_id,
            f'👤 Login: <b>{esc(step.username)}</b>\n\n'
            '🔒 <b>2-qadam:</b> parolingizni yozing\n'
            '<i>Maslahat: parol xabarini yozgach, uni o‘chirib yuboring.</i>',
            reply_markup=CANCEL_KEYBOARD,
        )
        return True
    if step.step == TelegramLoginStep.STEP_PASSWORD:
        from apps.accounts.models import User
        user = User.objects.filter(username__iexact=step.username, is_active=True).first()
        if user is not None and user.check_password(text):
            User.objects.filter(telegram_chat_id=str(chat_id)).exclude(pk=user.pk).update(telegram_chat_id='')
            user.telegram_chat_id = str(chat_id)
            fields = ['telegram_chat_id', 'updated_at']
            tg_username = (from_user or {}).get('username') or ''
            if tg_username:
                user.telegram_username = tg_username
                fields.append('telegram_username')
            user.save(update_fields=fields)
            step.delete()
            client.send_message(chat_id, welcome_text(user), reply_markup=role_keyboard(user))
        else:
            step.attempts += 1
            if step.attempts >= 3:
                step.delete()
                client.send_message(
                    chat_id,
                    '⛔️ <b>Uch marta xato kiritildi.</b>\nKirish jarayoni bekor qilindi. Qayta urinish uchun /start bosing.',
                )
            else:
                step.step = TelegramLoginStep.STEP_LOGIN
                step.username = ''
                step.save(update_fields=['username', 'step', 'attempts', 'updated_at'])
                client.send_message(
                    chat_id,
                    '⚠️ <b>Login yoki parol noto‘g‘ri.</b>\n\n👤 Loginni qayta yozing:',
                    reply_markup=CANCEL_KEYBOARD,
                )
        return True
    return False


def parent_report_text(parent):
    links = parent.children_links.select_related('student')[:10]
    if not links:
        return '🤷 <b>Farzandlar</b>\n\nSizga hali farzand biriktirilmagan. Maktab direktoriga murojaat qiling.'
    lines = ['👪 <b>Farzandlaringiz natijalari</b>\n']
    for link in links:
        student = link.student
        submitted = student.exam_attempts.filter(status__in=['submitted', 'auto_submitted'])
        attempts = submitted.order_by('-submitted_at')[:5]
        lines.append(f'\n🎓 <b>{esc(student.display_name)}</b> — jami {submitted.count()} ta topshirish')
        for attempt in attempts:
            lines.append(f'• {esc(attempt.exam.title)}: <b>{attempt.percentage}%</b>')
        if not attempts:
            lines.append('• Hali topshirishlar yo‘q.')
    return '\n'.join(lines)


def finance_report_text():
    from django.db.models import Sum
    from apps.billing.models import Payment, Subscription
    total_amount = Payment.objects.aggregate(value=Sum('amount'))['value'] or 0
    return (
        '💰 <b>Moliya hisoboti</b>\n\n'
        f'🧾 To‘lovlar soni: <b>{Payment.objects.count()}</b> ta\n'
        f'💵 Jami summa: <b>{total_amount}</b>\n'
        f'📦 Obunalar: <b>{Subscription.objects.count()}</b> ta'
    )


def general_report_text():
    snap = platform_snapshot()
    return (
        '📊 <b>Umumiy ma’lumot</b>\n\n'
        f'🏫 Maktablar: <b>{snap["schools"]}</b>\n'
        f'👥 Foydalanuvchilar: <b>{snap["users"]}</b>\n'
        f'📝 Imtihonlar: <b>{snap["exams"]}</b>'
    )


def _send_report(chat_id, user, kind):
    # Returns (ok, alert_text).
    is_super = user.is_superuser or user.role == 'superadmin'
    if kind == 'admin':
        if not is_super:
            return False, '⛔️ Bu bo‘lim faqat superadmin uchun.'
        send_admin_scan(force=True)
        return True, ''
    if kind == 'school':
        if user.role != 'school_admin' or not user.school_id:
            return False, '⛔️ Bu bo‘lim direktorlar uchun.'
        text, chart = director_report_text(user.school)
        notify_chat(chat_id, text, photo=chart, caption=text)
        return True, ''
    if kind == 'class':
        if user.role != 'teacher':
            return False, '⛔️ Bu bo‘lim ustozlar uchun.'
        text, chart = teacher_report_text(user)
        notify_chat(chat_id, text, photo=chart, caption=text)
        return True, ''
    if kind == 'my':
        if user.role != 'student':
            return False, '⛔️ Bu bo‘lim o‘quvchilar uchun.'
        text = student_result_text(user, since_hours=24 * 30) or '📭 So‘nggi 30 kunda yangi natija yo‘q.'
        client.send_message(chat_id, text)
        return True, ''
    if kind == 'children':
        if user.role != 'parent':
            return False, '⛔️ Bu bo‘lim ota-onalar uchun.'
        client.send_message(chat_id, parent_report_text(user))
        return True, ''
    if kind == 'finance':
        if user.role != 'finance_admin' and not is_super:
            return False, '⛔️ Bu bo‘lim moliya admini uchun.'
        client.send_message(chat_id, finance_report_text())
        return True, ''
    client.send_message(chat_id, general_report_text())
    return True, ''


def settings_text(st):
    from .models import TelegramBackupTarget, interval_label
    status = '🟢 <b>Yoqilgan</b>' if st.enabled else '🔴 <b>O‘chirilgan</b>'
    last = st.last_scan_at.strftime('%d.%m.%Y · %H:%M') if st.last_scan_at else 'hali yuborilmagan'
    targets_count = TelegramBackupTarget.objects.filter(is_active=True).count()
    backup_line = (
        '🛡 Zaxira: <b>majburiy</b> (yuborib bo‘lmasa — o‘chirish to‘xtaydi)'
        if st.require_backup else '🛡 Zaxira: <b>ixtiyoriy</b>'
    )
    return (
        '⚙️ <b>Bot sozlamalari</b> <i>(faqat superadmin)</i>\n\n'
        f'📊 Avto-skaner: {status}\n'
        f'⏱ Interval: <b>{interval_label(st.interval_minutes)}</b>\n'
        f'🕐 Oxirgi skaner: {last}\n'
        f'📦 Zaxira kanallari: <b>{targets_count} ta</b>\n'
        f'{backup_line}\n\n'
        'Intervalni tanlang 👇'
    )


def settings_keyboard(st):
    from .models import ALLOWED_INTERVALS, interval_label
    rows, row = [], []
    for minutes in ALLOWED_INTERVALS:
        mark = '✅ ' if st.interval_minutes == minutes else ''
        row.append(_btn(f'{mark}{interval_label(minutes)}', f'settings:interval:{minutes}'))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([_btn('🔴 O‘chirish' if st.enabled else '🟢 Yoqish', 'settings:toggle')])
    rows.append([_btn('🔄 Hozir skanerlash', 'settings:scan')])
    rows.append([_btn('📦 Zaxira kanallari', 'backup:open')])
    rows.append([_btn('🛡 Zaxira majburiy: HA' if st.require_backup else '🛡 Zaxira majburiy: YO‘Q', 'settings:backup_toggle')])
    rows.append([_btn('⬅️ Menyuga qaytish', 'menu:main')])
    return {'inline_keyboard': rows}


def _edit_or_send(chat_id, message_id, text, reply_markup=None):
    if message_id and client.edit_message_text(chat_id, message_id, text, reply_markup=reply_markup):
        return
    client.send_message(chat_id, text, reply_markup=reply_markup)


def _exams_scope(user):
    from apps.exams.models import Exam
    exams = Exam.objects.select_related('school', 'subject').order_by('-created_at')
    if not (user.is_superuser or user.role == 'superadmin'):
        exams = exams.filter(school=user.school)
    if user.role in ('student', 'parent'):
        exams = exams.filter(status__in=[Exam.Status.PUBLISHED, Exam.Status.LOCKED])
    return exams


def exams_list_text(user, limit=8):
    exams = list(_exams_scope(user)[:limit])
    if not exams:
        return '📝 <b>Imtihonlar</b>\n\nHozircha imtihonlar topilmadi.'
    status_emoji = {'draft': '📝', 'review': '🔍', 'published': '✅', 'locked': '🔒'}
    lines = ['📝 <b>So‘nggi imtihonlar</b>\n']
    for exam in exams:
        school_line = f' · {esc(exam.school.name)}' if exam.school else ''
        when = exam.starts_at.strftime('%d.%m %H:%M') if exam.starts_at else ''
        lines.append(
            f"{status_emoji.get(exam.status, '•')} <b>{esc(exam.title)}</b> — {esc(exam.subject.name if exam.subject else '')}"
            f"{school_line}\n   🕐 {when} · ❓ {exam.questions.count()} ta savol · {esc(exam.get_status_display())}"
        )
    lines.append('\nTo‘liq ro‘yxat saytda: /exams')
    return '\n'.join(lines)


def bank_info_text(user):
    from apps.exams.cleanup import RETENTION_DAYS, bank_pdf_url, old_exams_qs
    from apps.exams.models import Question
    exams = _exams_scope(user)
    exam_ids = list(exams.values_list('pk', flat=True))
    total_questions = Question.objects.filter(exam_id__in=exam_ids).count()
    old = old_exams_qs()
    if not (user.is_superuser or user.role == 'superadmin'):
        old = old.filter(school=user.school)
    old_count = old.count()
    text = (
        '📚 <b>Savollar banki</b>\n\n'
        f'📝 Imtihonlar: <b>{exams.count()} ta</b>\n'
        f'❓ Savollar: <b>{total_questions} ta</b>\n'
    )
    if old_count:
        text += f'🧹 {RETENTION_DAYS} kundan eski: <b>{old_count} ta</b> imtihon (tez orada o‘chiriladi — avval PDF yuklab oling!)\n'
    text += (
        '\n📄 <b>1 tugma bilan barcha savollarni PDFda yuklab olish:</b>\n'
        f"{bank_pdf_url()}\n\n"
        '<i>PDFda savollar variantlar va javoblar kaliti bilan birga keladi.</i>'
    )
    return text


def run_cleanup_now():
    """Superadmin manual cleanup: reminders + delete; returns stats."""
    from apps.exams.cleanup import run_monthly_cleanup
    from .models import TelegramBotSettings
    stats = run_monthly_cleanup(send_reminders=True)
    if not stats.get('aborted'):
        TelegramBotSettings.objects.filter(pk=1).update(last_cleanup_at=timezone.now())
    return stats


def cleanup_result_text(stats):
    if stats.get('aborted'):
        reasons = {
            'no_targets': '📦 Zaxira kanali sozlanmagan! ⚙️ Sozlamalar → 📦 Zaxira kanallari orqali qo‘shing.',
            'send_failed': '📦 Zaxira kanalga yuborib bo‘lmadi (internet/Telegram xatosi?).',
            'build_failed': '📦 Zaxira fayl yaratib bo‘lmadi.',
        }
        return (
            '⚠️ <b>Tozalash TO‘XTATILDI — ma’lumotlar o‘chirilmaydi!</b>\n\n'
            f"🧹 Imtihonlar: {stats.get('exams', 0)} ta topilgan edi.\n"
            f"{reasons.get(stats.get('reason', ''), '📦 Zaxira muammosi.')}\n"
            'Muammo hal bo‘lgach /tozalash qayta bosing.'
        )
    if not stats.get('deleted'):
        return '🧹 <b>Tozalash:</b> o‘chiriladigan eski imtihonlar topilmadi (30 kundan eski imtihon yo‘q).'
    backup_line = f"📦 Zaxira yuborildi: <b>{stats.get('backup_sent', 0)} ta</b> kanalga (PDF + XLSX)\n" if stats.get('backup_sent') else ''
    return (
        '🧹 <b>Tozalash bajarildi</b>\n\n'
        f'{backup_line}'
        f"🗑 Savollar o‘chirildi: <b>{stats['exams']} ta</b> imtihondagi {stats['questions']} ta savol\n"
        f"📊 Natijalar saqlandi: <b>{stats.get('results_kept', 0)} ta</b> urinish (bal/foiz)\n"
        f"🧹 Loglar tozalandi: <b>{stats.get('logs_cleaned', 0)} ta</b> yozuv\n"
        f"📩 Eslatma yuborildi: <b>{stats['reminded']} ta</b> foydalanuvchiga (superadmin, direktorlar, ustozlar)\n"
        'Savol banki yangilandi ✅'
    )


def backup_targets_text():
    from .models import TelegramBackupTarget
    targets = list(TelegramBackupTarget.objects.order_by('id'))
    if not targets:
        return (
            '📦 <b>Zaxira kanallari</b>\n\n'
            'Hali hech qanday kanal/guruh qo‘shilmagan.\n\n'
            'Avval botni kerakli <b>kanal/guruhga admin</b> qiling, keyin ➕ tugmasi '
            'yoki <code>/zaxira_add @kanal</code> orqali qo‘shing.\n\n'
            '⚠️ Kanal bo‘lmasa, oylik tozalash <b>to‘xtaydi</b> (ma’lumot o‘chirilmaydi) '
            'va sizga hisobot keladi.'
        )
    lines = [f'📦 <b>Zaxira kanallari</b> ({len(targets)} ta)\n']
    for t in targets:
        state = '' if t.is_active else ' <i>(o‘chiq)</i>'
        lines.append(f'• {esc(t.title or t.chat_id)} — <code>{esc(t.chat_id)}</code>{state}')
    lines.append('\n🗑 tugmasi kanalni ro‘yxatdan olib tashlaydi. Yangi qo‘shish uchun ➕ bosing.')
    return '\n'.join(lines)


def backup_targets_keyboard():
    from .models import TelegramBackupTarget
    rows = []
    for t in TelegramBackupTarget.objects.order_by('id'):
        label = (t.title or t.chat_id)[:28]
        rows.append([_btn(f'🗑 {label}', f'backup:del:{t.pk}')])
    rows.append([_btn('➕ Kanal/guruh qo‘shish', 'backup:add')])
    rows.append([_btn('⚙️ Sozlamalarga qaytish', 'settings:open')])
    return {'inline_keyboard': rows}


def _add_backup_target(chat_id, raw_value, user):
    from .models import TelegramBackupTarget
    candidate = (str(raw_value or '').strip().split() or [''])[0]
    valid = (
        (candidate.startswith('@') and len(candidate) > 2
         and all(ch.isalnum() or ch == '_' for ch in candidate[1:]))
        or (candidate.lstrip('-').isdigit() and len(candidate) >= 5)
    )
    if not valid:
        client.send_message(
            chat_id,
            '❌ Noto‘g‘ri format. <b>@username</b> (masalan @meningkanalim) '
            'yoki <b>chat ID</b> (-100...) yuboring.',
        )
        return None
    title = ''
    try:
        info = client.get_chat(candidate)
        if info:
            title = str(info.get('title') or info.get('username') or '')[:255]
    except Exception:
        title = ''
    target, created = TelegramBackupTarget.objects.update_or_create(
        chat_id=candidate,
        defaults={'title': title, 'is_active': True, 'created_by': user},
    )
    label = esc(target.title or target.chat_id)
    client.send_message(
        chat_id,
        ('✅ Qo‘shildi: ' if created else '✅ Yangilandi: ') + f'<b>{label}</b>\n'
        f'Endi oylik tozalashdan oldin zaxira shu yerga ham yuboriladi 📦',
        reply_markup=backup_targets_keyboard(),
    )
    return target


def _consume_backup_step(chat_id, raw_text, user):
    """If superadmin was asked to send a backup target, consume the text."""
    from .models import BackupTargetStep
    step = BackupTargetStep.objects.filter(chat_id=str(chat_id)).first()
    if step is None:
        return False
    BackupTargetStep.objects.filter(chat_id=str(chat_id)).delete()
    if not step.is_fresh():
        return False
    _add_backup_target(chat_id, raw_text, user)
    return True


def handle_callback_query(update):
    query = (update or {}).get('callback_query') or {}
    query_id = query.get('id')
    data = str(query.get('data') or '')
    message = query.get('message') or {}
    chat_id = (message.get('chat') or {}).get('id')
    message_id = message.get('message_id')
    if chat_id is None:
        return
    if data == 'login:cancel':
        _clear_step(chat_id)
        client.answer_callback_query(query_id, 'Bekor qilindi')
        _edit_or_send(chat_id, message_id, '❌ Kirish jarayoni bekor qilindi.\nQayta kirish uchun /start bosing.')
        return
    user = user_by_chat_id(chat_id)
    if user is None:
        if data == 'login:start':
            client.answer_callback_query(query_id)
            _start_login(chat_id)
        else:
            client.answer_callback_query(query_id, '🔐 Avval /start bilan kiring', show_alert=True)
        return
    is_super = user.is_superuser or user.role == 'superadmin'
    parts = data.split(':')
    action = parts[0]
    if action == 'menu':
        client.answer_callback_query(query_id)
        if len(parts) > 1 and parts[1] == 'help':
            _edit_or_send(chat_id, message_id, HELP_TEXT,
                          reply_markup={'inline_keyboard': [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]})
        else:
            _edit_or_send(chat_id, message_id, welcome_text(user), reply_markup=role_keyboard(user))
        return
    if action == 'report':
        ok, alert = _send_report(chat_id, user, parts[1] if len(parts) > 1 else '')
        client.answer_callback_query(query_id, alert or 'Tayyor ✅', show_alert=not ok)
        return
    if action == 'scan':
        if not is_super:
            client.answer_callback_query(query_id, '⛔️ Faqat superadmin uchun.', show_alert=True)
            return
        client.answer_callback_query(query_id, 'Skaner yuborilmoqda…')
        send_admin_scan(force=True)
        return
    if action == 'settings':
        if not is_super:
            client.answer_callback_query(query_id, '⛔️ Bu sozlamalar faqat superadmin uchun.', show_alert=True)
            return
        from .models import ALLOWED_INTERVALS, TelegramBotSettings
        st = TelegramBotSettings.get_solo()
        sub = parts[1] if len(parts) > 1 else 'open'
        if sub == 'interval' and len(parts) > 2:
            try:
                minutes = int(parts[2])
            except ValueError:
                minutes = None
            if minutes in ALLOWED_INTERVALS:
                st.interval_minutes = minutes
                st.save(update_fields=['interval_minutes', 'updated_at'])
            client.answer_callback_query(query_id, f'Interval saqlandi ✅')
        elif sub == 'toggle':
            st.enabled = not st.enabled
            st.save(update_fields=['enabled', 'updated_at'])
        elif sub == 'backup_toggle':
            st.require_backup = not st.require_backup
            st.save(update_fields=['require_backup', 'updated_at'])
            client.answer_callback_query(query_id, 'Zaxira majburiy yoqildi 🛡' if st.require_backup else 'Zaxira ixtiyoriy qilindi')
            client.answer_callback_query(query_id, 'Avto-skaner yoqildi ✅' if st.enabled else 'Avto-skaner o‘chirildi 🔴')
        elif sub == 'scan':
            client.answer_callback_query(query_id, 'Skaner yuborilmoqda…')
            send_admin_scan(force=True)
            st.refresh_from_db()
        else:
            client.answer_callback_query(query_id)
        _edit_or_send(chat_id, message_id, settings_text(st), reply_markup=settings_keyboard(st))
        return
    if action == 'bank':
        client.answer_callback_query(query_id)
        kb = {'inline_keyboard': [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]}
        if is_super:
            kb['inline_keyboard'].append([_btn('🧹 Eski imtihonlarni tozalash', 'cleanup:run')])
        _edit_or_send(chat_id, message_id, bank_info_text(user), reply_markup=kb)
        return
    if action == 'cleanup':
        if not is_super:
            client.answer_callback_query(query_id, '⛔️ Bu amal faqat superadmin uchun.', show_alert=True)
            return
        client.answer_callback_query(query_id, '🧹 Tozalanmoqda…')
        stats = run_cleanup_now()
        _edit_or_send(chat_id, message_id, cleanup_result_text(stats),
                      reply_markup={'inline_keyboard': [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]})
        return
    if action == 'backup':
        if not is_super:
            client.answer_callback_query(query_id, '⛔️ Bu amal faqat superadmin uchun.', show_alert=True)
            return
        from .models import BackupTargetStep, TelegramBackupTarget
        sub = parts[1] if len(parts) > 1 else 'open'
        if sub == 'add':
            BackupTargetStep.objects.update_or_create(chat_id=str(chat_id))
            client.answer_callback_query(query_id)
            _edit_or_send(
                chat_id, message_id,
                '📦 <b>Yangi zaxira kanali/guruhi</b>\n\n'
                'Kanal/guruhning <b>@username</b> sini yoki <b>chat ID</b> sini yozib yuboring.\n\n'
                'Misol: <code>@meningkanalim</code> yoki <code>-1001234567890</code>\n\n'
                '⚠️ Bot o‘sha kanal/guruhda <b>admin</b> bo‘lishi kerak!',
                reply_markup={'inline_keyboard': [[_btn('⬅️ Ro‘yxatga qaytish', 'backup:open')]]},
            )
            return
        if sub == 'del' and len(parts) > 2:
            TelegramBackupTarget.objects.filter(pk=parts[2]).delete()
            client.answer_callback_query(query_id, 'O‘chirildi 🗑')
        else:
            client.answer_callback_query(query_id)
        _edit_or_send(chat_id, message_id, backup_targets_text(), reply_markup=backup_targets_keyboard())
        return
    client.answer_callback_query(query_id, 'Noma’lum tugma', show_alert=True)


def _own_report_kind(user):
    if user.is_superuser or user.role == 'superadmin':
        return 'admin'
    return {
        'school_admin': 'school',
        'teacher': 'class',
        'student': 'my',
        'parent': 'children',
        'finance_admin': 'finance',
    }.get(user.role, 'general')


def handle_message(message):
    message = message or {}
    chat = message.get('chat') or {}
    chat_id = chat.get('id')
    raw_text = str(message.get('text') or '').strip()
    if chat_id is None or not raw_text:
        return
    command = raw_text.split()[0].split('@')[0].lower() if raw_text.startswith('/') else ''

    if command == '/cancel':
        existed = _step_exists(chat_id)
        _clear_step(chat_id)
        from .models import BackupTargetStep
        BackupTargetStep.objects.filter(chat_id=str(chat_id)).delete()
        client.send_message(chat_id, '❌ Kirish jarayoni bekor qilindi.\nQayta boshlash uchun /start bosing.' if existed else HELP_TEXT)
        return
    if not command and _handle_login_step(chat_id, raw_text, message.get('from')):
        return

    user = user_by_chat_id(chat_id)

    if command in ('/start', '/login'):
        if user is not None:
            if command == '/login':
                client.send_message(
                    chat_id,
                    f'✅ Siz allaqachon <b>{esc(user.display_name)}</b> sifatida kirgansiz ({esc(user.get_role_display())}).\n'
                    'Boshqa akkaunt bilan kirish uchun avval /logout bosing.',
                )
            else:
                client.send_message(chat_id, welcome_text(user), reply_markup=role_keyboard(user))
            return
        _start_login(chat_id)
        return

    if command == '/logout':
        if user is not None:
            from apps.accounts.models import User
            User.objects.filter(pk=user.pk).update(telegram_chat_id='')
            _clear_step(chat_id)
            client.send_message(chat_id, '👋 <b>Botdan chiqdingiz.</b> Xayr!\nQayta kirish uchun /start bosing.')
        else:
            client.send_message(chat_id, 'Siz botda kirmagansiz.\n/start bilan kirishingiz mumkin.')
        return

    if user is None:
        client.send_message(
            chat_id,
            '🔐 <b>Avval tizimga kiring.</b>\n/start bosing va loggingiz hamda parolingizni kiriting.',
            reply_markup={'inline_keyboard': [[_btn('🚀 Kirish', 'login:start')]]},
        )
        return

    is_super = user.is_superuser or user.role == 'superadmin'

    if command in ('/menyu', '/menu'):
        client.send_message(chat_id, welcome_text(user), reply_markup=role_keyboard(user))
        return
    if command == '/help':
        client.send_message(chat_id, HELP_TEXT,
                            reply_markup={'inline_keyboard': [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]})
        return
    if command == '/ping':
        client.send_message(chat_id, f'🏓 <b>Pong!</b> Bot tirik ✅\n🕐 {timezone.localtime().strftime("%H:%M:%S")}')
        return
    if command == '/platforma':
        if is_super:
            send_admin_scan(force=True)
        else:
            client.send_message(chat_id, '⛔️ Bu buyruq faqat platforma superadmini uchun.')
        return
    if command == '/sozlamalar':
        if not is_super:
            client.send_message(chat_id, '⛔️ Bot sozlamalari faqat superadmin uchun.')
            return
        from .models import TelegramBotSettings
        st = TelegramBotSettings.get_solo()
        client.send_message(chat_id, settings_text(st), reply_markup=settings_keyboard(st))
        return
    if command == '/hisobot':
        _send_report(chat_id, user, _own_report_kind(user))
        return
    if command == '/sinfim':
        if user.role == 'teacher':
            _send_report(chat_id, user, 'class')
        else:
            client.send_message(chat_id, '⛔️ “Sinfim” faqat ustozlar uchun.')
        return
    if command == '/natija':
        _send_report(chat_id, user, _own_report_kind(user))
        return
    if command == '/imtihonlar':
        client.send_message(chat_id, exams_list_text(user),
                            reply_markup={'inline_keyboard': [[_btn('📚 Savollar banki (PDF)', 'bank:info')]]})
        return
    if command == '/savollar':
        kb_rows = [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]
        if is_super:
            kb_rows.append([_btn('🧹 Eski imtihonlarni tozalash', 'cleanup:run')])
        client.send_message(chat_id, bank_info_text(user), reply_markup={'inline_keyboard': kb_rows})
        return
    if command == '/tozalash':
        if not is_super:
            client.send_message(chat_id, '⛔️ Bu buyruq faqat platforma superadmini uchun.')
            return
        client.send_message(chat_id, '🧹 Tozalanmoqda…')
        stats = run_cleanup_now()
        client.send_message(chat_id, cleanup_result_text(stats),
                            reply_markup={'inline_keyboard': [[_btn('⬅️ Menyuga qaytish', 'menu:main')]]})
        return
    if command == '/zaxira':
        if not is_super:
            client.send_message(chat_id, '⛔️ Bu buyruq faqat platforma superadmini uchun.')
            return
        client.send_message(chat_id, backup_targets_text(), reply_markup=backup_targets_keyboard())
        return
    if command == '/zaxira_add':
        if not is_super:
            client.send_message(chat_id, '⛔️ Bu buyruq faqat platforma superadmini uchun.')
            return
        raw_parts = raw_text.split(None, 1)
        if len(raw_parts) < 2 or not raw_parts[1].strip():
            client.send_message(chat_id, '📦 <b>Zaxira kanali qo‘shish</b>\n\nFormat: <code>/zaxira_add @kanal</code> yoki <code>/zaxira_add -1001234567890</code>\nBot o‘sha kanalda admin bo‘lishi kerak.')
            return
        _add_backup_target(chat_id, raw_parts[1], user)
        return
    if not command and is_super and _consume_backup_step(chat_id, raw_text, user):
        return
    # Unknown command or plain text from a linked user: show the role menu.
    client.send_message(chat_id, welcome_text(user), reply_markup=role_keyboard(user))

# --------------------------------------------------------------------------
# Polling + scheduler threads (started by `runserver` / run_telegram_bot)
# --------------------------------------------------------------------------

def run_polling():
    offset = None
    while True:
        try:
            updates, offset = client.get_updates(offset=offset, timeout=getattr(settings, 'TELEGRAM_POLL_TIMEOUT', 20))
            for update in updates:
                message = update.get('message') or {}
                if message:
                    handle_message(message)
                elif update.get('callback_query'):
                    handle_callback_query(update)
            # Small pause so a failing network/token cannot spin a busy loop.
            time.sleep(1)
        except Exception as exc:  # keep the bot alive
            logger.warning('Telegram polling error: %s', exc)
            time.sleep(5)


def run_scheduler():
    """Hourly scans by default; intervals are configurable in .env."""
    admin_interval = max(60, int(getattr(settings, 'TELEGRAM_ADMIN_SCAN_INTERVAL', 3600)))
    report_interval = max(60, int(getattr(settings, 'TELEGRAM_REPORT_INTERVAL', 3600)))
    student_interval = max(60, int(getattr(settings, 'TELEGRAM_STUDENT_INTERVAL', 3600)))
    last = {'admin': 0, 'reports': 0, 'students': 0}
    while True:
        now = time.monotonic()
        try:
            if now - last['admin'] >= 30:
                # send_admin_scan() itself checks the DB interval/enabled
                # flags (editable from the bot settings menu).
                send_admin_scan()
                last['admin'] = now
            if now - last['reports'] >= report_interval:
                send_director_reports()
                send_teacher_reports()
                last['reports'] = now
            if now - last['students'] >= student_interval:
                send_student_results(since_hours=max(1, student_interval // 3600))
                last['students'] = now
        except Exception as exc:
            logger.warning('Telegram scheduler error: %s', exc)
        time.sleep(5)


def start_bot_threads():
    global _started
    with _lock:
        if _started or not client.bot_enabled():
            return False
        _started = True
    threading.Thread(target=run_polling, name='telegram-polling', daemon=True).start()
    threading.Thread(target=run_scheduler, name='telegram-scheduler', daemon=True).start()
    logger.info('Telegram bot threads started')
    return True


# ---------------------------------------------------------------------------
# Stage 7: exam + subscription reminders, weekly parent digest, top-10 post,
# announcement broadcast (site -> bot).
# ---------------------------------------------------------------------------

def _urgent_subscribers():
    from apps.accounts.models import User
    return User.objects.exclude(telegram_chat_id='').filter(is_active=True)


def _already_sent(key):
    from apps.telegram_bot.models import ReminderSent
    return ReminderSent.objects.filter(key=key).exists()


def _mark_sent(key):
    from apps.telegram_bot.models import ReminderSent
    ReminderSent.objects.get_or_create(key=key)


def send_exam_reminders():
    """Warn students 1h before an exam; deduped via ReminderSent."""
    from apps.exams.models import Exam
    from apps.telegram_bot.models import TelegramBotSettings
    st = TelegramBotSettings.get_solo()
    if not getattr(st, 'exam_reminders_enabled', True):
        return 0
    now = timezone.now()
    horizon = now + timedelta(hours=2)
    exams = (
        Exam.objects.filter(status=Exam.Status.PUBLISHED, starts_at__lte=horizon, starts_at__gt=now)
        .select_related('school', 'class_group', 'subject')
        .order_by('starts_at')[:20]
    )
    sent = 0
    for exam in exams:
        key = f'examsoon:{exam.pk}:{exam.starts_at.date()}'
        if _already_sent(key):
            continue
        students = exam.class_group.enrollments.filter(is_active=True).values_list('student', flat=True)
        users = _urgent_subscribers().filter(pk__in=list(students))
        text = (f"⏰ <b>Imtihon yaqinlashmoqda!</b>\n"
                f"📝 {_esc(exam.title)}\n"
                f"📚 {_esc(exam.subject.name)}\n"
                f"🕐 Boshlanish: {exam.starts_at.strftime('%d.%m %H:%M')}\n"
                f"⏱ Davomiylik: {exam.duration_minutes} daqiqa\n"
                f"🔑 Kod: <code>{_esc(exam.access_code)}</code>")
        for user in users:
            if notify_user(user, text):
                sent += 1
        _mark_sent(key)
    return sent


def send_subscription_reminders():
    """Warn school admins 30/3/0 days before subscription expiry."""
    from apps.billing.models import Subscription
    now = timezone.now()
    sent = 0
    subs = Subscription.objects.filter(ends_at__isnull=False).select_related('school')
    for sub in subs:
        days_left = (sub.ends_at - now).days
        if days_left not in (30, 3, 0):
            continue
        key = f'sub:{sub.pk}:{days_left}:{sub.ends_at.date()}'
        if _already_sent(key):
            continue
        admins = _urgent_subscribers().filter(role='school_admin', school=sub.school)
        text = (f"💳 <b>Obuna muddati</b>\n"
                f"🏫 {_esc(sub.school.name)}\n"
                f"📅 Tugashiga {days_left} kun qoldi ({sub.ends_at.strftime('%d.%m.%Y')})\n"
                f"Platformadan obunani yangilang.")
        for admin in admins:
            if notify_user(admin, text):
                sent += 1
        _mark_sent(key)
    return sent


def send_weekly_parent_digest():
    """Monday-ish weekly digest to linked parents (gated by 6 days)."""
    from apps.schools.models import ParentLink as ParentStudent
    from apps.telegram_bot.models import TelegramBotSettings
    st = TelegramBotSettings.get_solo()
    if st.last_weekly_digest_at and timezone.now() - st.last_weekly_digest_at < timedelta(days=6):
        return 0
    if timezone.now().weekday() != 0:
        return 0  # Mondays only
    links = ParentStudent.objects.select_related('parent', 'student')[:500]
    parents = {}
    for link in links:
        parents.setdefault(link.parent_id, []).append(link)
    sent = 0
    for parent_id, parent_links in parents.items():
        parent = parent_links[0].parent
        if not parent.telegram_chat_id:
            continue
        lines = [f"👨‍👩‍👧 <b>Haftalik hisobot</b> — {parent.display_name}"]
        for link in parent_links:
            student = link.student
            recent = student.exam_attempts.filter(
                status__in=['submitted', 'auto_submitted'],
                submitted_at__gte=timezone.now() - timedelta(days=7),
            ).select_related('exam')[:5]
            if recent:
                lines.append(f"\n🎓 {_esc(student.display_name)}:")
                for attempt in recent:
                    lines.append(f"• {_esc(attempt.exam.title)}: {attempt.score}/{attempt.max_score} ({attempt.percentage}%)")
    # (loop continues below)
        text = '\n'.join(lines)
        if notify_user(parent, text):
            sent += 1
    if sent or links:
        TelegramBotSettings.objects.filter(pk=st.pk).update(last_weekly_digest_at=timezone.now())
    return sent


def send_weekly_top10():
    """Post the platform top-10 (points) to superadmin channels weekly."""
    from apps.accounts.models import User
    from apps.telegram_bot.models import TelegramBotSettings
    st = TelegramBotSettings.get_solo()
    if st.last_weekly_toppost_at and timezone.now() - st.last_weekly_toppost_at < timedelta(days=6):
        return 0
    if timezone.now().weekday() != 0:
        return 0
    tops = User.objects.filter(is_active=True, points__gt=0).order_by('-points')[:10]
    if not tops:
        return 0
    lines = ['🏆 <b>Hafta TOP-10 foydalanuvchilari</b>']
    medals = ['🥇', '🥈', '🥉']
    for idx, user in enumerate(tops, start=1):
        medal = medals[idx - 1] if idx <= 3 else f'{idx}.'
        school = user.school.name if user.school else ''
        lines.append(f'{medal} {_esc(user.display_name)} ({user.points} ball){(" · " + _esc(school)) if school else ""}')
    text = '\n'.join(lines)
    sent = 0
    for admin in _urgent_subscribers().filter(is_superuser=True):
        if notify_user(admin, text):
            sent += 1
    if sent:
        TelegramBotSettings.objects.filter(pk=st.pk).update(last_weekly_toppost_at=timezone.now())
    return sent


def broadcast_announcement(announcement):
    """Site announcement -> all linked bot users. Returns delivered count."""
    text = (f"📢 <b>{_esc(announcement.title)}</b>\n\n{_esc(announcement.body)}")
    sent = 0
    for user in _urgent_subscribers():
        if notify_user(user, text):
            sent += 1
    return sent
