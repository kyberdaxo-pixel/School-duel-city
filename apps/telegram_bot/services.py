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


def notify_user(user, text, photo=None, caption=''):
    chat_id = resolve_chat_id(user)
    if not chat_id:
        return False
    if photo:
        return client.send_photo(chat_id, photo, caption or text[:900])
    return client.send_message(chat_id, text)


def notify_chat(chat_id, text, photo=None, caption=''):
    if not chat_id:
        return False
    if photo:
        return client.send_photo(chat_id, photo, caption or text[:900])
    return client.send_message(chat_id, text)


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


def admin_scan_text(snap=None):
    snap = snap or platform_snapshot()
    arrow = '▲' if snap['growth_7d'] >= 0 else '▼'
    return (
        '📊 School Duel City — platforma skaneri\n'
        f"Maktablar: {snap['schools']} · Foydalanuvchilar: {snap['users']}\n"
        f"O‘quvchilar: {snap['students']} · Ustozlar: {snap['teachers']} · Sinflar: {snap['classes']}\n"
        f"Imtihonlar: {snap['exams']} · Bugungi topshirishlar: {snap['attempts_today']}\n"
        f"Yangi (1 soatda): {snap['new_users_1h']} · (24 soatda): {snap['new_users_24h']}\n"
        f"So‘nggi 7 kun: {snap['new_users_7d']} (oldingi 7 kun: {snap['prev_users_7d']}) "
        f"· O‘sish {arrow} {snap['growth_7d']}%"
    )


def send_admin_scan():
    chat_id = resolve_chat_id(role='superadmin')
    if not chat_id:
        return False
    snap = platform_snapshot()
    return notify_chat(chat_id, admin_scan_text(snap), photo=platform_chart(),
                       caption=admin_scan_text(snap))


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
        f'🏫 {school.name} — direktor hisoboti\n'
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
    lines = [f'👩‍🏫 {teacher.display_name} — sinflaringiz hisoboti']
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
        lines.append(f"• {attempt.exam.title}: {attempt.score}/{attempt.max_score} ({attempt.percentage}%)")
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


# --------------------------------------------------------------------------
# Bot commands (role based)
# --------------------------------------------------------------------------

HELP_TEXT = (
    'School Duel City bot\n'
    '/hisobot — rolingizga mos hisobot\n'
    '/sinfim — ustozlar uchun sinflar\n'
    '/natija — o‘quvchi uchun natijalar\n'
    '/platforma — superadmin uchun platforma skaneri (diagramma bilan)\n'
    '/help — yordam'
)


def user_by_chat_id(chat_id):
    from apps.accounts.models import User
    return User.objects.filter(telegram_chat_id=str(chat_id), is_active=True).first()


def handle_message(message):
    chat = (message or {}).get('chat') or {}
    chat_id = chat.get('id')
    text = str((message or {}).get('text') or '').strip().lower()
    if chat_id is None or not text.startswith('/'):
        return
    command = text.split()[0].split('@')[0]
    user = user_by_chat_id(chat_id)
    if user is None:
        client.send_message(chat_id,
            'Ro‘yxatdan o‘tgan foydalanuvchi topilmadi.\n'
            f'Chat ID: {chat_id}\n'
            'Profilingizdagi "Telegram chat ID" maydoniga shu raqamni kiriting — keyin bot rolingizga mos hisobotlar yuboradi.')
        return
    if command in ('/start', '/help'):
        client.send_message(chat_id, f'Assalomu alaykum, {user.display_name} ({user.get_role_display()})!\n{HELP_TEXT}')
        return
    if command == '/platforma':
        if user.is_superuser:
            send_admin_scan()
        else:
            client.send_message(chat_id, 'Bu buyruq faqat platforma superadmini uchun.')
        return
    if command == '/hisobot':
        if user.is_superuser:
            send_admin_scan()
        elif user.role == 'school_admin' and user.school:
            report, chart = director_report_text(user.school)
            notify_user(user, report, photo=chart, caption=report)
        elif user.role == 'teacher':
            report, chart = teacher_report_text(user)
            notify_user(user, report, photo=chart, caption=report)
        elif user.role == 'student':
            report = student_result_text(user, since_hours=24 * 30) or 'So‘nggi 30 kunda yangi natija yo‘q.'
            client.send_message(chat_id, report)
        else:
            client.send_message(chat_id, HELP_TEXT)
        return
    if command == '/sinfim':
        if user.role == 'teacher':
            report, chart = teacher_report_text(user)
            notify_user(user, report, photo=chart, caption=report)
        else:
            client.send_message(chat_id, '“Sinfim” faqat ustozlar uchun.')
        return
    if command == '/natija':
        if user.role == 'student':
            report = student_result_text(user, since_hours=24 * 30) or 'Hali natijalar yo‘q.'
            client.send_message(chat_id, report)
        elif user.role == 'teacher':
            report, chart = teacher_report_text(user)
            notify_user(user, report, photo=chart, caption=report)
        elif user.is_superuser or user.role == 'school_admin':
            handle_message({**message, 'text': '/hisobot'})
        else:
            client.send_message(chat_id, HELP_TEXT)
        return
    client.send_message(chat_id, HELP_TEXT)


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
            if now - last['admin'] >= admin_interval:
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
