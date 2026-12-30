from decimal import Decimal, InvalidOperation
from itertools import combinations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.decorators import role_required
from apps.billing.features import feature_required, locked_message, school_has_feature
from apps.core.services import calculate_elo, record_audit
from apps.schools.models import School
from .forms import DuelForm, LeagueSeasonForm, DuelAppealForm
from .models import Duel, DuelEntry, LeagueSeason, DuelAppeal, DuelChallenge, DuelMatch
from .services import diploma_pdf


def _global_duel_user(user):
    return user.is_superuser or user.role in ('moderator', 'support_agent')


def _duel_for_user(request, duel_id):
    duel = get_object_or_404(
        Duel.objects.select_related('challenger_school', 'opponent_school', 'class_group', 'season'),
        pk=duel_id,
    )
    if not _global_duel_user(request.user) and request.user.school_id not in (
        duel.challenger_school_id, duel.opponent_school_id
    ):
        raise PermissionDenied
    return duel


@login_required
@feature_required('duel_city')
def duels_view(request):
    duels = Duel.objects.select_related('challenger_school', 'opponent_school', 'season')
    if not _global_duel_user(request.user):
        if not request.user.school_id:
            duels = duels.none()
        else:
            duels = duels.filter(
                Q(challenger_school=request.user.school) | Q(opponent_school=request.user.school)
            )
    return render(request, 'duels/duels.html', {
        'duels': duels[:100], 'seasons': LeagueSeason.objects.all()[:20],
    })


@login_required
@feature_required('duel_city')
def duel_city_view(request):
    schools = School.objects.filter(is_active=True).order_by('-rating')
    active_duels = Duel.objects.filter(status=Duel.Status.ACTIVE).select_related('challenger_school', 'opponent_school')
    if not _global_duel_user(request.user):
        if request.user.school_id:
            active_duels = active_duels.filter(
                Q(challenger_school=request.user.school) | Q(opponent_school=request.user.school)
            )
        else:
            active_duels = active_duels.none()
    return render(request, 'duels/city.html', {'schools': schools, 'active_duels': active_duels})


@role_required('superadmin', 'school_admin')
@feature_required('duel_city_create')
def duel_create_view(request):
    school = None if request.user.is_superuser else request.user.school
    if not request.user.is_superuser and not school:
        raise PermissionDenied
    form = DuelForm(request.POST or None, school=school)
    if request.method == 'POST' and form.is_valid():
        duel = form.save(commit=False)
        duel.created_by = request.user
        duel.save()
        entry_class = duel.class_group if duel.format == Duel.Format.CLASS else None
        for entry_school in (duel.challenger_school, duel.opponent_school):
            DuelEntry.objects.get_or_create(
                duel=duel, school=entry_school, class_group=entry_class,
                defaults={'elo_before': entry_school.rating, 'elo_after': entry_school.rating},
            )
        record_audit(request, 'duel.created', duel, f'Bellashuv yaratildi: {duel.name}')
        messages.success(request, 'Bellashuv rejasi saqlandi.')
        return redirect('duel_detail', duel_id=duel.id)
    return render(request, 'duels/duel_form.html', {'form': form, 'title': 'Yangi bellashuv'})


@role_required('superadmin')
def season_create_view(request):
    form = LeagueSeasonForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        season = form.save()
        record_audit(request, 'duel.season_created', season, 'Liga mavsumi yaratildi')
        messages.success(request, 'Mavsum yaratildi.')
        return redirect('seasons')
    return render(request, 'schools/form.html', {'form': form, 'title': 'Yangi liga mavsumi'})


@login_required
@feature_required('duel_city')
def duel_detail_view(request, duel_id):
    duel = _duel_for_user(request, duel_id)
    entries = duel.entries.select_related('school', 'class_group').order_by('school__name')
    can_result = (
        (request.user.is_superuser or request.user.role == 'moderator')
        and duel.status not in (Duel.Status.COMPLETED, Duel.Status.CANCELLED)
    )
    return render(request, 'duels/duel_detail.html', {
        'duel': duel, 'entries': entries, 'can_result': can_result,
        'appeals': duel.appeals.select_related('school', 'created_by'),
    })


def _apply_elo(entries, adjusted_scores):
    """Apply ELO once, using a round-robin for leagues and 1v1 for two teams."""
    if len(entries) == 2:
        first, second = entries
        first_score = (
            Decimal('1') if adjusted_scores[first.id] > adjusted_scores[second.id]
            else Decimal('0.5') if adjusted_scores[first.id] == adjusted_scores[second.id]
            else Decimal('0')
        )
        for entry, opponent, score in (
            (first, second, first_score), (second, first, Decimal('1') - first_score)
        ):
            entry.elo_after = calculate_elo(entry.elo_before, opponent.elo_before, float(score))
            entry.is_winner = score == 1 and adjusted_scores[entry.id] > adjusted_scores[opponent.id]
        return

    deltas = {entry.id: Decimal('0') for entry in entries}
    highest_score = max(adjusted_scores.values())
    for entry in entries:
        entry.is_winner = adjusted_scores[entry.id] == highest_score
    for first, second in combinations(entries, 2):
        first_score = (
            Decimal('1') if adjusted_scores[first.id] > adjusted_scores[second.id]
            else Decimal('0.5') if adjusted_scores[first.id] == adjusted_scores[second.id]
            else Decimal('0')
        )
        second_score = Decimal('1') - first_score
        for entry, opponent, score in ((first, second, first_score), (second, first, second_score)):
            expected = 1 / (1 + 10 ** ((opponent.elo_before - entry.elo_before) / 400))
            deltas[entry.id] += Decimal('24') * (score - Decimal(str(expected)))
    for entry in entries:
        entry.elo_after = max(0, int(round(entry.elo_before + float(deltas[entry.id]))))


@role_required('superadmin', 'moderator')
@require_POST
@transaction.atomic
def duel_result_view(request, duel_id):
    duel = _duel_for_user(request, duel_id)
    if not request.user.is_superuser and not school_has_feature(duel.challenger_school, 'duel_city'):
        messages.error(request, locked_message(request.user, 'duel_moderation'))
        return redirect('duel_detail', duel_id=duel.id)
    duel = Duel.objects.select_for_update().get(pk=duel.pk)
    if duel.status in (Duel.Status.COMPLETED, Duel.Status.CANCELLED):
        messages.error(request, 'Bu bellashuvning natijasini qayta hisoblash mumkin emas.')
        return redirect('duel_detail', duel_id=duel.id)
    entries = list(
        DuelEntry.objects.select_for_update().filter(duel=duel).order_by('id')
    )
    if len(entries) < 2:
        messages.error(request, 'Bellashuvda kamida ikkita natija yozuvini yarating.')
        return redirect('duel_detail', duel_id=duel.id)
    if len({entry.school_id for entry in entries}) != len(entries):
        messages.error(request, 'Har bir maktab uchun bitta natija yozuvi bo‘lishi kerak.')
        return redirect('duel_detail', duel_id=duel.id)

    adjusted_scores = {}
    for entry in entries:
        try:
            score = Decimal(str(request.POST.get(f'score_{entry.id}', entry.average_score)))
            attendance = Decimal(str(request.POST.get(f'attendance_{entry.id}', entry.attendance_percent)))
        except (InvalidOperation, TypeError, ValueError):
            messages.error(request, 'Ball yoki qatnashuv foizi noto‘g‘ri.')
            return redirect('duel_detail', duel_id=duel.id)
        if not score.is_finite() or not attendance.is_finite() or score < 0 or score > Decimal('9999.99') or not 0 <= attendance <= 100:
            messages.error(request, 'Ball yoki qatnashuv foizi oralig‘i noto‘g‘ri.')
            return redirect('duel_detail', duel_id=duel.id)
        settings = getattr(entry.school, 'settings', None)
        threshold = settings.attendance_threshold if settings else Decimal('95')
        penalty_rate = settings.attendance_penalty if settings else Decimal('5')
        # The configured penalty rate is applied to the attendance shortfall.
        penalty = max(Decimal('0'), threshold - attendance) * penalty_rate / Decimal('100')
        adjusted = max(Decimal('0'), score - penalty)
        adjusted_scores[entry.id] = adjusted
        entry.average_score = score
        entry.adjusted_score = adjusted
        entry.attendance_percent = attendance
        entry.penalty_applied = attendance < threshold
        entry.elo_before = entry.school.rating

    _apply_elo(entries, adjusted_scores)
    for entry in entries:
        entry.save(update_fields=[
            'average_score', 'adjusted_score', 'attendance_percent', 'penalty_applied',
            'elo_before', 'elo_after', 'is_winner',
        ])
        entry.school.rating = entry.elo_after
        entry.school.save(update_fields=['rating', 'updated_at'])
    duel.status = Duel.Status.COMPLETED
    duel.save(update_fields=['status'])
    record_audit(request, 'duel.result_recorded', duel, 'Bellashuv natija, penalty va ELO hisoblandi')
    messages.success(request, 'Natija, 95% penalty va ELO bir martalik hisoblandi.')
    return redirect('duel_detail', duel_id=duel.id)


@login_required
@feature_required('duel_city')
def duel_appeal_view(request, duel_id):
    duel = _duel_for_user(request, duel_id)
    school = request.user.school
    if request.user.is_superuser:
        school = get_object_or_404(School, pk=request.GET.get('school') or request.POST.get('school') or duel.challenger_school_id)
    if not school or school.id not in (duel.challenger_school_id, duel.opponent_school_id):
        raise PermissionDenied
    form = DuelAppealForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        appeal = DuelAppeal.objects.create(duel=duel, school=school, reason=form.cleaned_data['reason'], created_by=request.user)
        record_audit(request, 'duel.appeal_submitted', appeal, 'Bellashuv nizomi yuborildi')
        messages.success(request, 'Nizom moderator tasdiqiga yuborildi.')
        return redirect('duel_detail', duel_id=duel.id)
    return render(request, 'duels/appeal.html', {'duel': duel, 'school': school, 'form': form})


@role_required('superadmin', 'moderator')
@require_POST
@transaction.atomic
def duel_appeal_review_view(request, appeal_id):
    appeal = get_object_or_404(DuelAppeal.objects.select_related('duel', 'school', 'created_by'), pk=appeal_id)
    if not request.user.is_superuser and not school_has_feature(appeal.duel.challenger_school, 'duel_city'):
        messages.error(request, locked_message(request.user, 'duel_moderation'))
        return redirect('duel_detail', duel_id=appeal.duel_id)
    if not _global_duel_user(request.user) and request.user.school_id not in (
        appeal.duel.challenger_school_id, appeal.duel.opponent_school_id
    ):
        raise PermissionDenied
    appeal = DuelAppeal.objects.select_for_update().get(pk=appeal.pk)
    if appeal.status != DuelAppeal.Status.PENDING:
        messages.error(request, 'Bu nizom avval ko‘rib chiqilgan.')
        return redirect('duel_detail', duel_id=appeal.duel_id)
    decision = request.POST.get('decision')
    if decision not in (DuelAppeal.Status.APPROVED, DuelAppeal.Status.REJECTED):
        raise PermissionDenied
    appeal.status = decision
    appeal.reviewed_at = timezone.now()
    appeal.save(update_fields=['status', 'reviewed_at'])
    record_audit(request, 'duel.appeal_reviewed', appeal, f'Nizom holati: {decision}')
    return redirect('duel_detail', duel_id=appeal.duel_id)


@login_required
@feature_required('duel_city')
def diploma_view(request, duel_id, school_id):
    duel = _duel_for_user(request, duel_id)
    school = get_object_or_404(School, pk=school_id)
    if not _global_duel_user(request.user) and request.user.school_id != school.id:
        raise PermissionDenied
    if school.id not in (duel.challenger_school_id, duel.opponent_school_id):
        raise PermissionDenied
    return diploma_pdf(duel, school)


@role_required('superadmin')
def seasons_view(request):
    """Superadmin: manage league seasons (create/edit/activate/delete)."""
    seasons = LeagueSeason.objects.annotate(duel_count=Count('duels')).order_by('-start_date')
    return render(request, 'duels/seasons.html', {'seasons': seasons})


@role_required('superadmin')
def season_update_view(request, season_id):
    season = get_object_or_404(LeagueSeason, pk=season_id)
    form = LeagueSeasonForm(request.POST or None, instance=season)
    if request.method == 'POST' and form.is_valid():
        form.save()
        if season.status == LeagueSeason.Status.ACTIVE:
            LeagueSeason.objects.exclude(pk=season.pk).filter(status=LeagueSeason.Status.ACTIVE).update(status=LeagueSeason.Status.COMPLETED)
        record_audit(request, 'duel.season_updated', season, f'Mavsum tahrirlandi: {season.name}')
        messages.success(request, 'Mavsum saqlandi.')
        return redirect('seasons')
    return render(request, 'schools/form.html', {'form': form, 'title': 'Mavsumni tahrirlash'})


@role_required('superadmin')
@require_POST
def season_activate_view(request, season_id):
    season = get_object_or_404(LeagueSeason, pk=season_id)
    LeagueSeason.objects.filter(status=LeagueSeason.Status.ACTIVE).exclude(pk=season.pk).update(status=LeagueSeason.Status.COMPLETED)
    season.status = LeagueSeason.Status.ACTIVE
    season.save(update_fields=['status'])
    record_audit(request, 'duel.season_activated', season, f'Mavsum faollashtirildi: {season.name}')
    messages.success(request, f'“{season.name}” faol mavsum bo‘ldi.')
    return redirect('seasons')


@role_required('superadmin')
@require_POST
def season_delete_view(request, season_id):
    season = get_object_or_404(LeagueSeason, pk=season_id)
    name = season.name
    season.delete()  # duels keep working: season FK is SET_NULL
    record_audit(request, 'duel.season_deleted', None, f'Mavsum o‘chirildi: {name}')
    messages.success(request, f'“{name}” mavsumi o‘chirildi.')
    return redirect('seasons')


@role_required('superadmin')
@require_POST
def duel_delete_view(request, duel_id):
    duel = get_object_or_404(Duel, pk=duel_id)
    name = duel.name
    record_audit(request, 'duel.deleted', duel, f'Bellashuv o‘chirildi: {name}')
    duel.delete()
    messages.success(request, f'“{name}” bellashuvi o‘chirildi.')
    return redirect('duels')


@role_required('superadmin')
@require_POST
def appeal_delete_view(request, appeal_id):
    """Superadmin can delete any nizom (appeal)."""
    appeal = get_object_or_404(DuelAppeal, pk=appeal_id)
    duel_id = appeal.duel_id
    record_audit(request, 'duel.appeal_deleted', appeal, 'Nizom o‘chirildi')
    appeal.delete()
    messages.success(request, 'Nizom o‘chirildi.')
    return redirect('duel_detail', duel_id=duel_id)


# ---------------------------------------------------------------------------
# 1v1 student challenges (Stage 7): pick class -> pick student -> bowl with
# random bank questions; opponent gets a floating toast with
# Accept / Decline / Later buttons.
# ---------------------------------------------------------------------------
from django.http import JsonResponse


def _is_online(user):
    if not getattr(user, 'last_seen_at', None):
        return False
    return (timezone.now() - user.last_seen_at).total_seconds() <= 180


def _class_students(class_group):
    seen = {}
    enrollments = (
        class_group.enrollments.filter(is_active=True)
        .select_related('student')
        .order_by('-academic_year__start_date')
    )
    for enr in enrollments:
        student = enr.student
        if student.role != 'student' or not student.is_active:
            continue
        seen.setdefault(student.pk, student)
    return sorted(seen.values(), key=lambda u: (u.first_name, u.last_name, u.username))


@role_required('student', 'teacher')
@feature_required('duel_1v1')
def challenge_page_view(request):
    from apps.schools.models import ClassGroup, Subject
    classes = (
        ClassGroup.objects.select_related('school')
        .filter(school__is_active=True)
        .order_by('school__name', 'grade', 'name')
    )
    subjects = Subject.objects.filter(is_active=True).order_by('name') if hasattr(Subject, 'is_active') else Subject.objects.order_by('name')
    my_challenges = (
        DuelChallenge.objects.filter(Q(challenger=request.user) | Q(opponent=request.user))
        .select_related('challenger', 'opponent', 'subject', 'match')
        .order_by('-created_at')[:12]
    )
    return render(request, 'duels/challenge.html', {
        'classes': classes, 'subjects': subjects, 'my_challenges': my_challenges,
    })


@role_required('student', 'teacher')
@feature_required('duel_1v1', api=True)
def class_students_api(request, class_id):
    from apps.schools.models import ClassGroup
    class_group = get_object_or_404(ClassGroup, pk=class_id)
    students = []
    for student in _class_students(class_group):
        if student.pk == request.user.pk:
            continue
        students.append({
            'id': student.pk,
            'name': student.display_name,
            'username': student.username,
            'points': student.points,
            'online': _is_online(student),
            'school': student.school.name if student.school else '',
        })
    return JsonResponse({'ok': True, 'class_name': class_group.name, 'students': students})


@role_required('student', 'teacher')
@require_POST
@feature_required('duel_1v1', api=True)
def challenge_create_view(request):
    from django.contrib.auth import get_user_model
    from apps.schools.models import Subject
    User = get_user_model()
    opponent = get_object_or_404(User, pk=request.POST.get('opponent_id'), is_active=True)
    subject = get_object_or_404(Subject, pk=request.POST.get('subject_id'))
    if opponent.pk == request.user.pk:
        return JsonResponse({'ok': False, 'error': 'O‘zingizga duel yuborib bo‘lmaydi'}, status=400)
    if opponent.role != 'student':
        return JsonResponse({'ok': False, 'error': 'Faqat o‘quvchiga duel yuboriladi'}, status=400)
    existing = DuelChallenge.objects.filter(
        challenger=request.user, opponent=opponent, subject=subject,
        status__in=[DuelChallenge.Status.PENDING, DuelChallenge.Status.SCHEDULED],
    ).order_by('-created_at').first()
    if existing is not None:
        return JsonResponse({'ok': True, 'challenge_id': existing.pk, 'reused': True})
    challenge = DuelChallenge.objects.create(
        challenger=request.user, opponent=opponent, subject=subject)
    return JsonResponse({
        'ok': True, 'challenge_id': challenge.pk, 'opponent_online': _is_online(opponent),
    })


def _start_duel_match(challenge):
    """Create the match + both quiz sessions with one random question set."""
    from apps.exams.quiz import create_quiz_session, pick_questions
    from apps.exams.models import QuizSession
    schools = [challenge.challenger.school, challenge.opponent.school]
    ids = pick_questions(challenge.subject, schools=schools, count=10)
    match = DuelMatch.objects.create(subject=challenge.subject, question_ids=list(ids))
    challenge.match = match
    challenge.status = DuelChallenge.Status.ACCEPTED
    challenge.responded_at = timezone.now()
    challenge.save(update_fields=['match', 'status', 'responded_at'])
    create_quiz_session(challenge.challenger, challenge.subject, QuizSession.Purpose.DUEL,
                        duel_match=match, question_ids=ids)
    opp_session = create_quiz_session(challenge.opponent, challenge.subject, QuizSession.Purpose.DUEL,
                                      duel_match=match, question_ids=ids)
    return match, opp_session


@login_required
@feature_required('duel_1v1', api=True)
def incoming_duels_api(request):
    """Polling payload for floating duel toasts (opponent + challenger updates)."""
    me = request.user
    now = timezone.now()
    toasts = []
    # Incoming invites (pending) and due scheduled invites.
    incoming = (
        DuelChallenge.objects.filter(opponent=me)
        .select_related('challenger', 'subject')
        .order_by('-created_at')[:10]
    )
    for ch in incoming:
        if ch.status == DuelChallenge.Status.PENDING:
            toasts.append({
                'kind': 'invite', 'id': ch.pk,
                'title': f'⚔️ Duel chaqiruvi · {ch.subject.name}',
                'text': f'{ch.challenger.display_name} sizni duelga taklif qildi!',
                'actions': ['accept', 'decline', 'later'],
            })
        elif ch.status == DuelChallenge.Status.SCHEDULED and ch.scheduled_for and ch.scheduled_for <= now:
            toasts.append({
                'kind': 'due', 'id': ch.pk,
                'title': f'⏰ Vaqt keldi! · {ch.subject.name}',
                'text': f'{ch.challenger.display_name} bilan duel vaqti bo‘ldi!',
                'actions': ['accept', 'decline'],
            })
    # Challenger-side updates.
    outgoing = (
        DuelChallenge.objects.filter(challenger=me)
        .select_related('opponent', 'subject', 'match')
        .order_by('-created_at')[:10]
    )
    for ch in outgoing:
        if ch.status == DuelChallenge.Status.DECLINED:
            toasts.append({
                'kind': 'declined', 'id': ch.pk,
                'title': '❌ Duel rad etildi',
                'text': f'{ch.opponent.display_name} duelni rad etdi ({ch.subject.name}).',
                'actions': [],
            })
        elif ch.status == DuelChallenge.Status.SCHEDULED and ch.responded_at:
            when = ch.scheduled_for.strftime('%d.%m %H:%M') if ch.scheduled_for else ''
            toasts.append({
                'kind': 'scheduled', 'id': ch.pk,
                'title': '📅 Duel rejalashtirildi',
                'text': f'{ch.opponent.display_name} bilan duel {when} da bo‘ladi ({ch.subject.name}).',
                'actions': [],
            })
        elif ch.status in (DuelChallenge.Status.ACCEPTED, DuelChallenge.Status.FINISHED) and ch.match_id:
            from apps.exams.models import QuizSession
            session = QuizSession.objects.filter(duel_match=ch.match, user=me).first()
            toasts.append({
                'kind': 'started', 'id': ch.pk,
                'title': '⚔️ Duel boshlandi!',
                'text': f'{ch.opponent.display_name} duelni qabul qildi ({ch.subject.name}). Savollarga javob bering!',
                'actions': ['play'],
                'play_url': f'/quiz/{session.pk}/' if session else '/duels/challenge/',
            })
    return JsonResponse({'ok': True, 'toasts': toasts})


@role_required('student', 'teacher')
@require_POST
@feature_required('duel_1v1', api=True)
def challenge_respond_view(request, challenge_id):
    challenge = get_object_or_404(
        DuelChallenge.objects.select_related('challenger', 'opponent', 'subject'),
        pk=challenge_id, opponent=request.user)
    action = request.POST.get('action', '')
    if action == 'decline':
        challenge.status = DuelChallenge.Status.DECLINED
        challenge.responded_at = timezone.now()
        challenge.save(update_fields=['status', 'responded_at'])
        return JsonResponse({'ok': True, 'result': 'declined'})
    if action == 'later':
        try:
            hours = int(request.POST.get('hours', ''))
        except (TypeError, ValueError):
            hours = 0
        if not (1 <= hours <= 24):
            return JsonResponse({'ok': False, 'error': 'Soat 1–24 oralig‘ida bo‘lishi kerak'}, status=400)
        challenge.status = DuelChallenge.Status.SCHEDULED
        challenge.scheduled_for = timezone.now() + timezone.timedelta(hours=hours)
        challenge.responded_at = timezone.now()
        challenge.save(update_fields=['status', 'scheduled_for', 'responded_at'])
        return JsonResponse({
            'ok': True, 'result': 'scheduled',
            'scheduled_for': challenge.scheduled_for.strftime('%d.%m.%Y %H:%M'),
        })
    if action == 'accept':
        if challenge.status not in (DuelChallenge.Status.PENDING, DuelChallenge.Status.SCHEDULED):
            return JsonResponse({'ok': False, 'error': 'Bu chaqiruv endi faol emas'}, status=400)
        match, opp_session = _start_duel_match(challenge)
        if not match.question_ids:
            return JsonResponse({'ok': False, 'error': f'Bu fan bo‘yicha savollar bankida savol topilmadi'}, status=400)
        return JsonResponse({'ok': True, 'result': 'started', 'play_url': f'/quiz/{opp_session.pk}/'})
    return JsonResponse({'ok': False, 'error': 'Noma’lum amal'}, status=400)


def maybe_finish_duel(session):
    """After a duel quiz is graded: finish match when both players are done."""
    if session.purpose != 'duel' or session.duel_match_id is None:
        return
    match = session.duel_match
    if match.status == DuelMatch.Status.FINISHED:
        return
    sessions = list(match.sessions.all())
    if len(sessions) < 2 or any(s.status != s.Status.FINISHED for s in sessions):
        return
    by_user = {s.user_id: s for s in sessions}
    challenge = match.challenges.order_by('id').first()
    if challenge is None:
        return
    ch_session = by_user.get(challenge.challenger_id)
    op_session = by_user.get(challenge.opponent_id)
    if ch_session is None or op_session is None:
        return
    match.challenger_score = ch_session.correct_count
    match.opponent_score = op_session.correct_count
    if ch_session.correct_count > op_session.correct_count:
        match.winner = challenge.challenger
    elif op_session.correct_count > ch_session.correct_count:
        match.winner = challenge.opponent
    match.status = DuelMatch.Status.FINISHED
    match.finished_at = timezone.now()
    match.save(update_fields=['challenger_score', 'opponent_score', 'winner', 'status', 'finished_at'])
    challenge.status = DuelChallenge.Status.FINISHED
    challenge.save(update_fields=['status'])
    if match.winner is not None:
        from apps.accounts.services import award_points
        award_points(match.winner, 30, 'duel_win', reference=f'match:{match.pk}')

