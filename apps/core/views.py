from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render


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


def not_found_view(request, exception=None):
    return render(request, '404.html', status=404)


def server_error_view(request):
    return render(request, '500.html', status=500)


def migrate_debug_view(request):
    """TEMPORARY diagnostic: run migrations and return the outcome."""
    import traceback
    from io import StringIO

    if request.GET.get('key') != 'sdc-diag-2026':
        return JsonResponse({'error': 'forbidden'}, status=403)
    from django.core.management import call_command

    out = StringIO()
    try:
        call_command('migrate', run_syncdb=True, verbosity=1,
                     interactive=False, stdout=out)
        return JsonResponse({'ok': True, 'output': out.getvalue()[-6000:]})
    except Exception:
        return JsonResponse({
            'ok': False,
            'output': out.getvalue()[-2000:],
            'error': traceback.format_exc()[-6000:],
        }, status=500)
