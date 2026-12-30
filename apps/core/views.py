from django.conf import settings
from django.contrib import messages
from django.db import connection
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.billing.features import feature_required


def home_view(request):
    """Public landing page with non-private platform activity."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    from apps.duels.models import Duel
    from apps.exams.models import Exam
    from apps.schools.models import School

    active_schools = School.objects.filter(is_active=True)
    published_exams = Exam.objects.filter(status=Exam.Status.PUBLISHED)
    active_duels = Duel.objects.filter(status__in=[Duel.Status.SCHEDULED, Duel.Status.ACTIVE])
    school_count = active_schools.count()
    exam_count = published_exams.count()
    duel_count = active_duels.count()
    is_demo = not (school_count or exam_count or duel_count)
    stats = {
        'schools': 12 if is_demo else school_count,
        'exams': 48 if is_demo else exam_count,
        'duels': 24 if is_demo else duel_count,
    }
    schools = active_schools.order_by('-rating')[:4]
    exams = published_exams.select_related('school', 'class_group', 'subject').order_by('starts_at')[:4]
    duels = active_duels.select_related('challenger_school', 'opponent_school').order_by('starts_at')[:3]
    return render(request, 'core/home.html', {
        'stats': stats, 'schools': schools, 'exams': exams, 'duels': duels, 'is_demo': is_demo,
    })


def health_view(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        database = 'ok'
        status = 200
    except Exception:
        database = 'unavailable'
        status = 503
    return JsonResponse({'status': database, 'database': connection.vendor, 'service': 'School Duel City'}, status=status)


@require_POST
def acknowledge_text_view(request):
    """Record that the logged-in user read a popup text (announcement/terms)."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'error': 'Tizimga kirmagansiz'}, status=403)
    from apps.core.models import PlatformText, TextAcknowledgement
    kind = request.POST.get('kind', '')
    if kind not in (TextAcknowledgement.KIND_TERMS, TextAcknowledgement.KIND_ANNOUNCEMENT):
        return JsonResponse({'ok': False, 'error': 'Noma’lum matn turi'}, status=400)
    texts = PlatformText.get_solo()
    version = texts.terms_version if kind == TextAcknowledgement.KIND_TERMS else texts.announcement_version
    TextAcknowledgement.objects.update_or_create(
        user=request.user, kind=kind, defaults={'version': version})
    return JsonResponse({'ok': True, 'kind': kind, 'version': version})


def platform_texts_view(request):
    """Superadmin page: edit announcement, terms and privacy texts."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect('dashboard' if request.user.is_authenticated else 'login')
    from apps.core.forms import PlatformTextForm
    from apps.core.models import PlatformText
    texts = PlatformText.get_solo()
    if request.method == 'POST':
        old_title, old_announcement, old_terms = texts.announcement_title, texts.announcement_body, texts.terms_body
        form = PlatformTextForm(request.POST, instance=texts)
        if form.is_valid():
            new = form.save(commit=False)
            if new.announcement_body != old_announcement or new.announcement_title != old_title:
                new.announcement_version += 1
            if new.terms_body != old_terms:
                new.terms_version += 1
            new.save()
            messages.success(request, 'Matnlar muvaffaqiyatli saqlandi.')
            return redirect('platform_texts')
    else:
        form = PlatformTextForm(instance=texts)
    return render(request, 'core/platform_texts.html', {'form': form, 'platform_text': texts})



def not_found_view(request, exception=None):
    return render(request, '404.html', status=404)


def server_error_view(request):
    return render(request, '500.html', status=500)



@login_required
@feature_required('announcements')
def announcements_view(request):
    """Announcement bell page: everyone reads; superadmin publishes."""
    from apps.core.models import Announcement, AnnouncementRead
    if request.method == 'POST' and request.user.is_superuser:
        title = (request.POST.get('title') or '').strip()[:180]
        body = (request.POST.get('body') or '').strip()
        if title and body:
            ann = Announcement.objects.create(title=title, body=body, created_by=request.user)
            sent = 0
            if request.POST.get('broadcast'):
                try:
                    from apps.telegram_bot.services import broadcast_announcement
                    sent = broadcast_announcement(ann)
                except Exception:
                    sent = 0
            messages.success(request, f'E’lon joylandi! Botga yuborildi: {sent} ta chat.' if sent else 'E’lon joylandi!')
            return redirect('announcements')
        messages.error(request, 'Sarlavha va matn kiriting.')
        return redirect('announcements')
    announcements = list(Announcement.objects.filter(is_published=True).select_related('created_by')[:30])
    read_ids = set(AnnouncementRead.objects.filter(user=request.user).values_list('announcement_id', flat=True))
    for ann in announcements:
        ann.is_read = ann.pk in read_ids
    # Opening the page marks everything as read (badge clears).
    new_reads = [AnnouncementRead(announcement=ann, user=request.user)
                 for ann in announcements if ann.pk not in read_ids]
    if new_reads:
        AnnouncementRead.objects.bulk_create(new_reads, ignore_conflicts=True)
    return render(request, 'core/announcements.html', {'announcements': announcements})


def system_health_view(request):
    """Superadmin: platform health at a glance."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect('dashboard' if request.user.is_authenticated else 'login')
    from apps.accounts.models import User
    from apps.exams.models import Exam, ExamAttempt, Question
    from apps.telegram_bot import client as tg_client
    from apps.telegram_bot.models import TelegramBackupTarget, TelegramBotSettings
    st = TelegramBotSettings.get_solo()
    try:
        from django.db import connection
        db_info = f'{connection.vendor}'
    except Exception:
        db_info = 'noma’lum'
    context = {
        'db_info': db_info,
        'users_count': User.objects.filter(is_active=True).count(),
        'exams_count': Exam.objects.count(),
        'questions_count': Question.objects.count(),
        'attempts_count': ExamAttempt.objects.count(),
        'bot_enabled': tg_client.bot_enabled(),
        'settings': st,
        'backup_targets': TelegramBackupTarget.objects.filter(is_active=True).count(),
        'open_exams': Exam.objects.filter(status=Exam.Status.PUBLISHED).count(),
    }
    return render(request, 'core/system_health.html', context)


@require_POST
def backup_now_view(request):
    """Superadmin: send the full-platform backup to channels right now."""
    if not (request.user.is_authenticated and request.user.is_superuser):
        return redirect('login')
    from apps.exams.cleanup import _active_backup_targets, _report_to_superadmins, _send_backup_to_targets
    from apps.telegram_bot.models import TelegramBotSettings
    targets = _active_backup_targets()
    if not targets:
        messages.error(request, 'Zaxira kanali sozlanmagan. Botdan ⚙️ Sozlamalar → 📦 Zaxira kanallari orqali qo‘shing.')
        return redirect('system_health')
    try:
        ok, failed, _err = _send_backup_to_targets(targets, expiring_count=0)
    except Exception as exc:
        messages.error(request, f'Zaxira yaratib/yuborib bo‘lmadi: {exc}')
        return redirect('system_health')
    if ok:
        TelegramBotSettings.objects.filter(pk=1).update(last_backup_at=timezone.now())
        suffix = f' Yuborib bo‘lmadi: {", ".join(failed)}' if failed else ''
        messages.success(request, f'✅ Zaxira {ok} ta kanalga yuborildi (PDF + XLSX).{suffix}')
        _report_to_superadmins(f'📦 Qo‘lda zaxira: {ok} ta kanalga yuborildi.')
    else:
        messages.error(request, f'Zaxira hech bir kanalga yetib bormadi: {", ".join(failed)}')
    return redirect('system_health')
