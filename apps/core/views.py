from django.conf import settings
from django.contrib import messages
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST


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

