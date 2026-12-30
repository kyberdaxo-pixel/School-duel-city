from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.billing.services import can_create_exam
from apps.schools.models import School, Enrollment
from apps.core.decorators import role_required
from apps.billing.features import feature_required, locked_message, user_has_feature
from apps.core.services import attendance_for_exam, client_ip, record_audit
from .forms import ExamForm, QuestionForm, AbsenceExcuseForm
from .models import Exam, Question, QuestionOption, ExamAttempt, ExamEvent, AbsenceExcuse, QuizSession, Certificate
from .services import get_or_create_attempt, finish_attempt, save_answers, ordered_questions, ordered_options, attempt_deadline, check_deadline


def _school(request):
    if request.user.is_superuser:
        school_id = request.GET.get('school') or request.POST.get('school')
        school = get_object_or_404(School, pk=school_id) if school_id else School.objects.order_by('id').first()
        if school:
            return school
    elif request.user.school:
        return request.user.school
    raise PermissionDenied


def _exam_for_user(request, exam_id):
    exam = get_object_or_404(Exam.objects.select_related('school', 'subject', 'class_group', 'academic_year'), pk=exam_id)
    if not request.user.is_superuser and exam.school_id != request.user.school_id:
        raise PermissionDenied
    return exam


def _student_enrolled(exam, student):
    """Whether a student belongs to the exam's class and academic year."""
    if not exam.class_group_id or not exam.academic_year_id:
        return False
    return Enrollment.objects.filter(
        student=student,
        class_group=exam.class_group,
        academic_year=exam.academic_year,
        is_active=True,
        class_group__school=exam.school,
        student__school=exam.school,
    ).exists()


@role_required('superadmin', 'school_admin', 'teacher', 'student', 'parent')
def exams_view(request):
    if request.user.role == 'parent' and not user_has_feature(request.user, 'parent_exams'):
        messages.error(request, locked_message(request.user, 'parent_exams'))
        return redirect('my_results')
    exams = Exam.objects.select_related('school', 'subject', 'class_group')
    if not request.user.is_superuser:
        exams = exams.filter(school=request.user.school)
    if request.user.role in ('student', 'parent') and not request.user.is_superuser:
        exams = exams.filter(status__in=[Exam.Status.PUBLISHED, Exam.Status.LOCKED])
    status = request.GET.get('status')
    if status:
        exams = exams.filter(status=status)
    from apps.exams.cleanup import old_exams_qs
    old_qs = old_exams_qs()
    if not request.user.is_superuser:
        old_qs = old_qs.filter(school=request.user.school)
    return render(request, 'exams/exams.html', {
        'exams': exams[:100], 'statuses': Exam.Status.choices, 'selected_status': status,
        'old_exams_count': old_qs.count(),
    })


@role_required('superadmin', 'school_admin', 'teacher')
def exam_create_view(request):
    school = _school(request)
    if not can_create_exam(school):
        messages.error(request, 'Obuna muddati tugagan. Yang test yaratish uchun obunani yangilang.')
        return redirect('billing')
    form = ExamForm(request.POST or None, school=school)
    if request.method == 'POST' and form.is_valid():
        exam = form.save(commit=False)
        exam.school = school
        exam.created_by = request.user
        exam.save()
        record_audit(request, 'exam.created', exam, f'Imtihon yaratildi: {exam.title}')
        messages.success(request, 'Imtihon qoralamasi yaratildi. Endi savollarni qo‘shing.')
        return redirect('exam_detail', exam_id=exam.id)
    return render(request, 'exams/exam_form.html', {'form': form, 'title': 'Yangi imtihon', 'school': school})


@role_required('superadmin', 'school_admin', 'teacher', 'student', 'parent')
def exam_detail_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    is_staff = request.user.is_superuser or request.user.role in ('school_admin', 'teacher')
    if not is_staff:
        if exam.status not in (Exam.Status.PUBLISHED, Exam.Status.LOCKED):
            raise PermissionDenied
        if request.user.role == 'student' and not _student_enrolled(exam, request.user):
            raise PermissionDenied
    attempts = exam.attempts.select_related('student')
    if not is_staff:
        if request.user.role == 'parent':
            child_ids = request.user.children_links.values_list('student_id', flat=True)
            attempts = attempts.filter(student_id__in=child_ids)
        else:
            attempts = attempts.filter(student=request.user)
    # The question bank and correct answers are staff-only.  Students receive
    # questions in the vaqtli urinish instead of browsing the bank early.
    questions = exam.questions.prefetch_related('options') if is_staff else []
    attendance = attendance_for_exam(exam) if is_staff else None
    return render(request, 'exams/exam_detail.html', {'exam': exam, 'questions': questions, 'attempts': attempts[:100], 'is_staff': is_staff, 'attendance': attendance})


@role_required('superadmin', 'school_admin', 'teacher')
def exam_update_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    if exam.status == Exam.Status.LOCKED or (exam.attempts.exists() and exam.status != Exam.Status.DRAFT):
        messages.error(request, 'Topshirilgandan yoki yopilgandan keyingi imtihonni tahrirlash mumkin emas.')
        return redirect('exam_detail', exam_id=exam.id)
    school = exam.school
    form = ExamForm(request.POST or None, instance=exam, school=school)
    if request.method == 'POST' and form.is_valid():
        form.save()
        record_audit(request, 'exam.updated', exam, 'Imtihon ma’lumotlari yangilandi')
        return redirect('exam_detail', exam_id=exam.id)
    return render(request, 'exams/exam_form.html', {'form': form, 'title': 'Imtihonni tahrirlash', 'school': school, 'exam': exam})


@role_required('superadmin', 'school_admin', 'teacher')
@require_POST
def exam_status_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    new_status = request.POST.get('status')
    if new_status not in dict(Exam.Status.choices):
        raise PermissionDenied
    allowed_transitions = {
        Exam.Status.DRAFT: {Exam.Status.REVIEW, Exam.Status.PUBLISHED},
        Exam.Status.REVIEW: {Exam.Status.DRAFT, Exam.Status.PUBLISHED},
        Exam.Status.PUBLISHED: {Exam.Status.LOCKED},
        Exam.Status.LOCKED: set(),
    }
    if new_status == exam.status:
        return redirect('exam_detail', exam_id=exam.id)
    if new_status not in allowed_transitions[exam.status]:
        messages.error(request, 'Bu holatlar o‘rtasidagi o‘tish ruxsat etilmagan.')
        return redirect('exam_detail', exam_id=exam.id)
    if new_status == Exam.Status.PUBLISHED:
        if not exam.questions.exists():
            messages.error(request, 'Chop etishdan oldin kamida bir savol qo‘shing.')
            return redirect('exam_detail', exam_id=exam.id)
        if any(question.kind in ('single', 'multiple') and not question.options.exists() for question in exam.questions.all()):
            messages.error(request, 'Tanlov savollarining barcha variantlari to‘g‘ri to‘ldirilishi kerak.')
            return redirect('exam_detail', exam_id=exam.id)
    exam.status = new_status
    if new_status == Exam.Status.LOCKED:
        exam.locked_at = timezone.now()
    exam.save(update_fields=['status', 'locked_at', 'updated_at'])
    record_audit(request, 'exam.status_changed', exam, f'Holat: {new_status}')
    return redirect('exam_detail', exam_id=exam.id)


@role_required('superadmin', 'school_admin', 'teacher')
def question_create_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    if exam.status == Exam.Status.LOCKED or (exam.attempts.exists() and exam.status not in (Exam.Status.DRAFT, Exam.Status.REVIEW)):
        messages.error(request, 'Topshirilgandan yoki yopilgandan keyingi imtihonga savol qo‘shib bo‘lmaydi.')
        return redirect('exam_detail', exam_id=exam.id)
    form = QuestionForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            question = form.save(commit=False)
            question.exam = exam
            question.save()
            if question.kind in ('single', 'multiple'):
                from .models import QuestionOption
                lines = [line.strip() for line in form.cleaned_data['options'].splitlines() if line.strip()]
                correct_numbers = {
                    int(value.strip()) for value in form.cleaned_data['correct_options'].split(',')
                    if value.strip()
                }
                for index, text in enumerate(lines, start=1):
                    QuestionOption.objects.create(
                        question=question, text=text,
                        is_correct=index in correct_numbers, order=index,
                    )
        record_audit(request, 'exam.question_created', question, 'Savol qo‘shildi')
        messages.success(request, 'Savol saqlandi.')
        return redirect('exam_detail', exam_id=exam.id)
    return render(request, 'exams/question_form.html', {'form': form, 'exam': exam})


@role_required('superadmin', 'school_admin', 'teacher', 'student')
def exam_take_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    if request.user.role != 'student' and not request.user.is_superuser:
        messages.error(request, 'Imtihonni faqat o‘quvchilar topshira oladi.')
        return redirect('exam_detail', exam_id=exam.id)
    if not request.user.is_superuser and not _student_enrolled(exam, request.user):
        messages.error(request, 'Bu imtihon sizning sinfingizga biriktirilmagan.')
        return redirect('exam_detail', exam_id=exam.id)

    # An attempt that was already open must be allowed to finish even after
    # exam.ends_at.  Otherwise a student could be stuck in_progress forever.
    existing_attempt = exam.attempts.filter(
        student=request.user, status=ExamAttempt.Status.IN_PROGRESS
    ).first()
    final_existing_submission = (
        request.method == 'POST' and existing_attempt is not None
        and request.POST.get('action') != 'save'
    )
    if not exam.is_open and not final_existing_submission:
        if existing_attempt:
            was_in_progress = existing_attempt.status == ExamAttempt.Status.IN_PROGRESS
            existing_attempt = check_deadline(existing_attempt)
            if was_in_progress and existing_attempt.status != ExamAttempt.Status.IN_PROGRESS:
                record_audit(request, 'exam.auto_submitted', existing_attempt, 'Vaqt tugagach javob avtomatik topshirildi')
        else:
            messages.error(request, 'Bu imtihon hozir ochiq emas.')
        return redirect('exam_detail', exam_id=exam.id)
    if not exam.questions.exists() and not final_existing_submission:
        messages.error(request, 'Imtihon savollari tayyor bo‘lguncha boshlanmaydi.')
        return redirect('exam_detail', exam_id=exam.id)

    attempt = existing_attempt
    if attempt is None:
        attempt, created = get_or_create_attempt(exam, request.user, request)
    if attempt is None:
        messages.error(request, 'Urinishlar chegarasi tugadi.')
        return redirect('exam_detail', exam_id=exam.id)

    if request.method == 'POST':
        if request.POST.get('action') == 'save':
            if timezone.now() >= attempt_deadline(attempt):
                was_in_progress = attempt.status == ExamAttempt.Status.IN_PROGRESS
                attempt = check_deadline(attempt)
                if was_in_progress and attempt.status != ExamAttempt.Status.IN_PROGRESS:
                    record_audit(request, 'exam.auto_submitted', attempt, 'Vaqt tugagach javob avtomatik topshirildi')
                messages.error(request, 'Vaqt tugagani uchun javob o‘zgartirilmadi.')
                return redirect('exam_detail', exam_id=exam.id)
            save_answers(attempt, request.POST)
            messages.success(request, 'Javoblar vaqtincha saqlandi.')
            return redirect('exam_take', exam_id=exam.id)

        # Save the final browser payload before checking the clock.  This
        # preserves the last answers when the timer expires between autosaves.
        save_answers(attempt, request.POST)
        automatic = timezone.now() >= attempt_deadline(attempt)
        finish_attempt(attempt, None, automatic=automatic)
        if automatic:
            record_audit(request, 'exam.auto_submitted', attempt, 'Vaqt tugagach javob avtomatik topshirildi')
        else:
            record_audit(request, 'exam.submitted', attempt, f'{exam.title} topshirildi')
        messages.success(request, f'Javobingiz qabul qilindi. Ball: {attempt.score}/{attempt.max_score}')
        return redirect('exam_detail', exam_id=exam.id)

    was_in_progress = attempt.status == ExamAttempt.Status.IN_PROGRESS
    attempt = check_deadline(attempt)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        if was_in_progress:
            record_audit(request, 'exam.auto_submitted', attempt, 'Vaqt tugagach javob avtomatik topshirildi')
        return redirect('exam_detail', exam_id=exam.id)
    questions = []
    existing = {answer.question_id: answer for answer in attempt.answers.prefetch_related('selected_options')}
    for question in ordered_questions(attempt):
        answer = existing.get(question.id)
        selected = set(answer.selected_options.values_list('id', flat=True)) if answer else set()
        questions.append({
            'question': question,
            'options': ordered_options(attempt, question),
            'selected': selected,
            'numeric': answer.numeric_answer if answer else '',
        })
    return render(request, 'exams/exam_take.html', {
        'exam': exam, 'attempt': attempt, 'questions': questions,
        'deadline': attempt_deadline(attempt), 'deadline_timestamp': int(attempt_deadline(attempt).timestamp()),
    })


@role_required('superadmin', 'school_admin', 'teacher', 'student')
@feature_required('absence')
def absence_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    is_staff = request.user.is_superuser or request.user.role in ('school_admin', 'teacher')
    if not is_staff and not _student_enrolled(exam, request.user):
        raise PermissionDenied
    excuses = exam.absence_excuses.select_related('student', 'reviewed_by')
    if not is_staff:
        excuses = excuses.filter(student=request.user)
    form = AbsenceExcuseForm(request.POST or None, request.FILES or None)
    existing_excuse = None if is_staff else excuses.first()
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'submit' and not is_staff:
            if existing_excuse and existing_excuse.status != AbsenceExcuse.Status.PENDING:
                messages.error(request, 'Ko‘rib chiqilgan so‘rovni qayta yuborish mumkin emas.')
                return redirect('absence', exam_id=exam.id)
            if form.is_valid():
                with transaction.atomic():
                    excuse = AbsenceExcuse.objects.select_for_update().filter(
                        exam=exam, student=request.user
                    ).first()
                    if excuse and excuse.status != AbsenceExcuse.Status.PENDING:
                        messages.error(request, 'So‘rov moderator tomonidan ko‘rib chiqildi.')
                        return redirect('absence', exam_id=exam.id)
                    document = form.cleaned_data.get('document')
                    if excuse and not document:
                        document = excuse.document
                    excuse, _ = AbsenceExcuse.objects.update_or_create(
                        exam=exam, student=request.user,
                        defaults={
                            'reason': form.cleaned_data['reason'],
                            'document': document or None,
                            'status': AbsenceExcuse.Status.PENDING,
                            'reviewed_by': None,
                            'reviewed_at': None,
                        },
                    )
                record_audit(request, 'exam.absence_requested', excuse, 'Uzrli sabab so‘rovi yuborildi')
                messages.success(request, 'Uzrli sabab so‘rovi admin tasdiqiga yuborildi.')
                return redirect('absence', exam_id=exam.id)
        elif action == 'review' and is_staff:
            excuse = get_object_or_404(excuses, pk=request.POST.get('excuse'))
            decision = request.POST.get('decision')
            if decision not in (AbsenceExcuse.Status.APPROVED, AbsenceExcuse.Status.REJECTED):
                raise PermissionDenied
            if excuse.status != AbsenceExcuse.Status.PENDING:
                messages.error(request, 'Bu so‘rov avval ko‘rib chiqilgan.')
                return redirect('absence', exam_id=exam.id)
            excuse.status = decision
            excuse.reviewed_by = request.user
            excuse.reviewed_at = timezone.now()
            excuse.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'updated_at'])
            record_audit(request, 'exam.absence_reviewed', excuse, f'Uzrli sabab: {decision}')
            return redirect('absence', exam_id=exam.id)
    return render(request, 'exams/absence.html', {
        'exam': exam, 'excuses': excuses, 'form': form, 'is_staff': is_staff,
        'existing_excuse': existing_excuse,
    })


@role_required('superadmin', 'school_admin', 'teacher', 'student')
@require_POST
def exam_autosave_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    attempt = get_object_or_404(ExamAttempt, pk=request.POST.get('attempt'), exam=exam)
    if attempt.student_id != request.user.id:
        raise PermissionDenied
    was_in_progress = attempt.status == ExamAttempt.Status.IN_PROGRESS
    attempt = check_deadline(attempt)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        if was_in_progress:
            record_audit(request, 'exam.auto_submitted', attempt, 'Vaqt tugagach javob avtomatik topshirildi')
        return JsonResponse({'ok': False, 'error': 'attempt_closed', 'auto_submitted': True}, status=409)
    save_answers(attempt, request.POST)
    return JsonResponse({'ok': True, 'saved_at': timezone.now().isoformat()})


@role_required('superadmin', 'school_admin', 'teacher', 'student')
@require_POST
def exam_event_view(request, exam_id):
    exam = _exam_for_user(request, exam_id)
    attempt = get_object_or_404(ExamAttempt, pk=request.POST.get('attempt'), exam=exam)
    if attempt.student_id != request.user.id:
        raise PermissionDenied
    if request.POST.get('event') != 'tab_switch':
        return JsonResponse({'ok': False, 'error': 'unknown_event'}, status=400)
    was_in_progress = attempt.status == ExamAttempt.Status.IN_PROGRESS
    attempt = check_deadline(attempt)
    if attempt.status != ExamAttempt.Status.IN_PROGRESS:
        if was_in_progress:
            record_audit(request, 'exam.auto_submitted', attempt, 'Vaqt tugagach javob avtomatik topshirildi')
        return JsonResponse({'ok': False, 'error': 'attempt_closed', 'auto_submitted': True}, status=409)
    attempt.tab_switches += 1
    attempt.save(update_fields=['tab_switches'])
    ExamEvent.objects.create(attempt=attempt, event_type=ExamEvent.EventType.TAB_SWITCH, metadata={'ip': client_ip(request)})
    return JsonResponse({'ok': True, 'tab_switches': attempt.tab_switches})


@role_required('superadmin', 'school_admin', 'teacher')
@require_POST
def exam_delete_view(request, exam_id):
    """Delete an exam with its questions/attempts (staff of the same school)."""
    exam = get_object_or_404(Exam, pk=exam_id)
    if not request.user.is_superuser:
        if exam.school_id != request.user.school_id:
            raise PermissionDenied
        if request.user.role == 'teacher' and exam.created_by_id != request.user.pk and not request.user.teacher_assignments.filter(subject_id=exam.subject_id).exists():
            raise PermissionDenied
    title = exam.title
    record_audit(request, 'exam.deleted', exam, f'Imtihon o‘chirildi: {title}')
    exam.delete()
    messages.success(request, f'“{title}” imtihoni o‘chirildi.')
    return redirect('exams')


def _bank_exams_for_user(request):
    """Exams whose questions the user may download as one PDF bank."""
    exams = Exam.objects.select_related('school', 'subject', 'class_group').prefetch_related('questions__options')
    if request.user.is_superuser:
        return exams.order_by('-created_at')
    exams = exams.filter(school=request.user.school)
    if request.user.role == 'teacher':
        from django.db.models import Q
        exams = exams.filter(
            Q(created_by=request.user)
            | Q(subject_id__in=request.user.teacher_assignments.values('subject_id'))
        )
    return exams.order_by('-created_at')


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('bank_pdf')
def exam_bank_pdf_view(request):
    """Download ALL visible question banks as a single PDF (one button)."""
    from apps.exams.pdf_export import questions_pdf_response
    exams = _bank_exams_for_user(request)
    if request.GET.get('older') == '1':
        from apps.exams.cleanup import old_exams_qs
        old_ids = set(old_exams_qs().values_list('pk', flat=True))
        exams = [e for e in exams if e.pk in old_ids]
    return questions_pdf_response(exams, filename='savollar-banki.pdf', title='Savollar banki')


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('bank_pdf')
def exam_questions_pdf_view(request, exam_id):
    """Download one exam's questions as PDF."""
    from apps.exams.pdf_export import questions_pdf_response
    exam = get_object_or_404(Exam, pk=exam_id)
    if not request.user.is_superuser:
        if exam.school_id != request.user.school_id:
            raise PermissionDenied
    return questions_pdf_response([exam], filename=f'imtihon_{exam.id}_savollar.pdf', title=exam.title)


@role_required('superadmin')
@require_POST
def exam_cleanup_view(request):
    """Superadmin: remind everyone + delete exams older than 30 days."""
    from apps.exams.cleanup import run_monthly_cleanup
    stats = run_monthly_cleanup(send_reminders=True)
    if stats.get('aborted'):
        reasons = {
            'no_targets': 'zaxira kanali sozlanmagan — botdan ⚙️ Sozlamalar → 📦 Zaxira kanallari orqali qo‘shing',
            'send_failed': 'zaxira kanalga yuborib bo‘lmadi (internet/Telegram xatosi)',
            'build_failed': 'zaxira fayl yaratib bo‘lmadi',
        }
        messages.error(
            request,
            f"Tozalash TO‘XTATILDI — ma’lumotlar o‘chirilmaydi: {reasons.get(stats.get('reason', ''), 'zaxira muammosi')}. "
            'Superadmin botiga hisobot yuborildi.',
        )
    elif stats['deleted']:
        backup_part = f" Zaxira {stats.get('backup_sent', 0)} ta kanalga yuborildi." if stats.get('backup_sent') else ''
        messages.success(
            request,
            f"Tozalash bajarildi: {stats['exams']} ta imtihonning {stats['questions']} ta savoli o‘chirildi; "
            f"{stats.get('results_kept', 0)} ta natija (bal/foiz) saqlanib qoldi; "
            f"{stats.get('logs_cleaned', 0)} ta keraksiz log tozalandi; "
            f"{stats['reminded']} ta foydalanuvchiga bot orqali eslatma yuborildi.{backup_part}",
        )
    else:
        messages.info(request, 'Tozalanadigan eski imtihonlar topilmadi (30 kundan eski imtihon yo‘q).')
    record_audit(request, 'exam.monthly_cleanup', None, str(stats))
    return redirect('exams')


# ---------------------------------------------------------------------------
# Stage 7: quiz player (duels/teacher tests), teacher test, question import,
# auto-test generator, join-by-code, certificates.
# ---------------------------------------------------------------------------

def _quiz_for_user(request, session_id):
    session = get_object_or_404(QuizSession, pk=session_id)
    if session.user_id != request.user.pk and not request.user.is_superuser:
        raise PermissionDenied
    return session


@role_required('superadmin', 'teacher', 'student')
def quiz_play_view(request, session_id):
    from apps.exams.quiz import grade_quiz
    session = _quiz_for_user(request, session_id)
    _needed = 'duel_1v1' if session.purpose == session.Purpose.DUEL else 'teacher_test'
    if not user_has_feature(request.user, _needed):
        messages.error(request, locked_message(request.user, _needed))
        return redirect('dashboard')
    questions = session.questions()
    if request.method == 'POST' and session.status == session.Status.IN_PROGRESS:
        grade_quiz(session, request.POST)
        if session.purpose == QuizSession.Purpose.DUEL:
            from apps.duels.views import maybe_finish_duel
            maybe_finish_duel(session)
        return redirect('quiz_play', session_id=session.pk)
    duel_status = ''
    if session.purpose == QuizSession.Purpose.DUEL and session.duel_match_id:
        match = session.duel_match
        others = [s for s in match.sessions.all() if s.pk != session.pk]
        other_done = bool(others) and others[0].status == others[0].Status.FINISHED
        if match.status == match.Status.FINISHED:
            duel_status = f"Duel yakunlandi! G‘olib: {match.winner.display_name if match.winner else 'Durrang'}"
        elif session.status == session.Status.FINISHED and not other_done:
            duel_status = '⏳ Raqib hali javob bermadi — natija u tugatgach chiqadi.'
    return render(request, 'exams/quiz_play.html', {
        'session': session, 'questions': questions, 'duel_status': duel_status,
    })


@role_required('superadmin', 'teacher')
@feature_required('teacher_test')
def teacher_test_view(request):
    from apps.exams.quiz import bank_questions, create_quiz_session
    from apps.schools.models import Subject
    school = request.user.school
    subjects = []
    for subject in Subject.objects.order_by('name'):
        count = bank_questions(subject, school=school).count() if not request.user.is_superuser else bank_questions(subject).count()
        if count:
            subjects.append({'subject': subject, 'count': count})
    if request.method == 'POST':
        subject = get_object_or_404(Subject, pk=request.POST.get('subject_id'))
        session = create_quiz_session(
            request.user, subject, QuizSession.Purpose.TEACHER_TEST,
            school=None if request.user.is_superuser else school, count=10)
        if not session.question_ids:
            messages.error(request, 'Bu fan bo‘yicha savollar banki bo‘sh.')
            return redirect('teacher_test')
        return redirect('quiz_play', session_id=session.pk)
    return render(request, 'exams/teacher_test.html', {'subjects': subjects})


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('excel_import')
def exam_import_view(request):
    """Import questions from an .xlsx file into a chosen exam/template."""
    from io import BytesIO
    exams = _bank_exams_for_user(request).order_by('-created_at')[:100]
    if request.method == 'POST':
        exam = get_object_or_404(Exam, pk=request.POST.get('exam_id'))
        if not request.user.is_superuser and exam.school_id != request.user.school_id:
            raise PermissionDenied
        upload = request.FILES.get('file')
        if not upload:
            messages.error(request, 'Fayl tanlanmagan.')
            return redirect('exam_import')
        from openpyxl import load_workbook
        try:
            workbook = load_workbook(BytesIO(upload.read()), data_only=True)
        except Exception:
            messages.error(request, 'Faylni o‘qib bo‘lmadi — .xlsx shablonni yuklang.')
            return redirect('exam_import')
        sheet = workbook.active
        created, errors = 0, []
        letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
        for row_no, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
            values = [str(c).strip() if c is not None else '' for c in (list(row) + [''] * 6)[:6]]
            text, kind_raw, points_raw, variants_raw, correct_raw, explanation = values
            if not text:
                continue
            kind_map = {'bir javob': 'single', 'bir nechta javob': 'multiple',
                        'raqam': 'numeric', 'raqam / formula': 'numeric', 'ochiq javob': 'essay', 'essay': 'essay'}
            kind = kind_map.get(kind_raw.lower(), 'single')
            try:
                points = max(1, int(float(points_raw))) if points_raw else 1
            except ValueError:
                points = 1
            order = exam.questions.count() + created + 1
            question = Question.objects.create(
                exam=exam, text=text, kind=kind, points=points, order=order,
                explanation=explanation,
                correct_numeric_answer=correct_raw if kind == 'numeric' else '')
            if kind in ('single', 'multiple'):
                variants = [v.strip() for v in variants_raw.split('|') if v.strip()]
                if len(variants) < 2:
                    question.delete()
                    errors.append(f'{row_no}-qator: kamida 2 ta variant kerak (| bilan ajrating)')
                    continue
                correct_idx = set()
                for token in correct_raw.replace(';', ',').split(','):
                    token = token.strip()
                    if not token:
                        continue
                    if len(token) == 1 and token.upper() in letters:
                        correct_idx.add(letters.index(token.upper()))
                    elif token in variants:
                        correct_idx.add(variants.index(token))
                for idx, variant in enumerate(variants):
                    QuestionOption.objects.create(
                        question=question, text=variant[:500],
                        is_correct=idx in correct_idx, order=idx + 1)
                if not correct_idx:
                    question.delete()
                    errors.append(f'{row_no}-qator: to‘g‘ri javob belgilanmagan (A/B/C yoki matn)')
                    continue
            created += 1
        msg = f'Import: {created} ta savol qo‘shildi.'
        if errors:
            msg += ' Xatolar: ' + '; '.join(errors[:5])
            messages.warning(request, msg)
        else:
            messages.success(request, msg)
        record_audit(request, 'exam.questions_imported', exam, msg)
        return redirect('exam_detail', exam_id=exam.pk)
    return render(request, 'exams/import_questions.html', {'exams': exams})


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('excel_import')
def exam_import_template_view(request):
    from io import BytesIO
    from openpyxl import Workbook
    from django.http import HttpResponse
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'Savollar'
    sheet.append(['Savol matni', 'Turi', 'Ball', 'Variantlar (| bilan)', 'To‘g‘ri javob (A/B/C yoki matn)', 'Izoh'])
    sheet.append(['2+2 nimaga teng?', 'Bir javob', 1, '3 | 4 | 5', 'B', 'Oddiy misol'])
    sheet.append(['5*6=?', 'Raqam / formula', 2, '', '30', ''])
    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(output.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="savollar-shabloni.xlsx"'
    return response


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('auto_test')
def exam_auto_create_view(request):
    """Generate an exam automatically from random bank questions."""
    from apps.exams.quiz import pick_questions
    from apps.schools.models import ClassGroup, Subject
    school = request.user.school if not request.user.is_superuser else None
    if request.method == 'POST':
        subject = get_object_or_404(Subject, pk=request.POST.get('subject_id'))
        class_group = get_object_or_404(ClassGroup, pk=request.POST.get('class_group_id'))
        exam_school = class_group.school
        try:
            count = int(request.POST.get('count', '10'))
        except ValueError:
            count = 10
        count = max(1, min(count, 40))
        title = (request.POST.get('title') or '').strip() or f'{subject.name} — avto test'
        from apps.schools.models import AcademicYear
        year = class_group.academic_year
        now = timezone.now()
        exam = Exam.objects.create(
            school=exam_school, academic_year=year, subject=subject, class_group=class_group,
            title=title, status=Exam.Status.DRAFT,
            starts_at=now, ends_at=now + timedelta(days=7),
            duration_minutes=max(10, count * 2), created_by=request.user)
        ids = pick_questions(subject, school=exam_school, count=count)
        sources = Question.objects.filter(pk__in=ids).prefetch_related('options')
        by_id = {q.pk: q for q in sources}
        for order, qid in enumerate(ids, start=1):
            src = by_id[qid]
            new_q = Question.objects.create(
                exam=exam, text=src.text, kind=src.kind, points=src.points, order=order,
                correct_numeric_answer=src.correct_numeric_answer, explanation=src.explanation)
            for opt in src.options.all():
                QuestionOption.objects.create(question=new_q, text=opt.text, is_correct=opt.is_correct, order=opt.order)
        messages.success(request, f'Avto-test yaratildi: {len(ids)} ta savol (qoralama).')
        return redirect('exam_detail', exam_id=exam.pk)
    classes = ClassGroup.objects.select_related('school')
    if school is not None:
        classes = classes.filter(school=school)
    return render(request, 'exams/auto_test.html', {
        'subjects': Subject.objects.order_by('name'),
        'classes': classes.order_by('school__name', 'grade', 'name'),
    })


@role_required('student', 'teacher')
@require_POST
@feature_required('join_by_code')
def exam_join_view(request):
    code = (request.POST.get('access_code') or '').strip().upper()
    exam = Exam.objects.filter(access_code__iexact=code).first()
    if exam is None:
        messages.error(request, 'Kod topilmadi — 6 belgili imtihon kodini tekshiring.')
        return redirect('exams')
    if not request.user.is_superuser and exam.school_id != request.user.school_id:
        messages.error(request, 'Bu imtihon sizning maktabingizga tegishli emas.')
        return redirect('exams')
    if not exam.is_open:
        messages.error(request, 'Bu imtihon hozir ochiq emas (vaqt oralig‘ini tekshiring).')
        return redirect('exams')
    return redirect('exam_take', exam_id=exam.pk)


def _certificate_code():
    import secrets
    alphabet = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
    return ''.join(secrets.choice(alphabet) for _ in range(10))


@role_required('superadmin', 'school_admin', 'teacher')
@require_POST
@feature_required('certificates')
def certificate_issue_view(request):
    """Issue a certificate for a finished attempt (>=80%) and download PDF."""
    attempt = get_object_or_404(ExamAttempt.objects.select_related('exam', 'student', 'exam__subject'), pk=request.POST.get('attempt_id'))
    if not request.user.is_superuser and attempt.exam.school_id != request.user.school_id:
        raise PermissionDenied
    percent = attempt.percentage
    if percent < 80:
        messages.error(request, 'Sertifikat faqat 80% va undan yuqori natijaga beriladi.')
        return redirect('exam_detail', exam_id=attempt.exam_id)
    cert = Certificate.objects.create(
        code=_certificate_code(), user=attempt.student,
        title=f'{attempt.exam.title} — imtihon sertifikati',
        subject=attempt.exam.subject,
        score_text=f'{percent}% ({int(attempt.score)}/{attempt.max_score} ball)',
        issued_by=request.user)
    record_audit(request, 'certificate.issued', cert, cert.code)
    from apps.exams.certificates import certificate_pdf_response
    return certificate_pdf_response(cert)


def certificate_verify_view(request, code):
    cert = get_object_or_404(Certificate.objects.select_related('user', 'subject'), code__iexact=code)
    return render(request, 'exams/certificate_verify.html', {'certificate': cert})
