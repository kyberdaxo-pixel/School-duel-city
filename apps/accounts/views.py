import csv
import hashlib
import hmac
import io
import secrets
import time
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login as auth_login, logout as auth_logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.core.exceptions import ValidationError as DjangoValidationError
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.decorators import role_required
from apps.billing.features import feature_required, school_has_feature
from apps.core.services import client_ip, record_audit
from .forms import (
    ProfileForm, ProfileChangeRequestForm, PlatformPasswordChangeForm, UserCreateForm,
    UserEditForm, UserImportForm,
    TwoFactorForm, PasswordResetRequestForm, PasswordResetConfirmForm,
    InvitationCreateForm, InvitationRegisterForm,
)
from .models import ProfileChangeRequest, User, LoginSession, PasswordResetToken, InvitationCode
from .rbac import can_manage_user, roles_for_actor, SCHOOL_MANAGED_ROLES, ALL_ASSIGNABLE_ROLES
from .services import apply_change_request, current_class_and_subjects, reject_change_request


def _start_session(request, user):
    auth_login(request, user)
    request.session['_token_version'] = user.token_version
    user.last_login_ip = client_ip(request)
    user.save(update_fields=['last_login_ip', 'updated_at'])
    LoginSession.objects.create(
        user=user, session_key=request.session.session_key,
        ip_address=client_ip(request), user_agent=request.META.get('HTTP_USER_AGENT', '')[:1000],
        last_seen=timezone.now(),
    )


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        if user.two_factor_enabled:
            request.session['pending_2fa_user'] = user.pk
            request.session['pending_2fa_version'] = user.token_version
            return redirect('two_factor_login')
        _start_session(request, user)
        record_audit(request, 'auth.login', user, f'{user.username} tizimga kirdi')
        messages.success(request, f'{user.get_role_display()} roli bilan tizimga kirdingiz.')
        if user.must_change_password:
            messages.info(request, 'Xavfsizlik uchun birinchi kirishda parolni almashtiring.')
            return redirect('profile')
        return redirect('dashboard')
    return render(request, 'accounts/login.html', {'form': form, 'hide_chrome': True})


def two_factor_login(request):
    user_id = request.session.get('pending_2fa_user')
    if not user_id:
        return redirect('login')
    user = get_object_or_404(User, pk=user_id, is_active=True)
    if not user.two_factor_enabled or request.session.get('pending_2fa_version') != user.token_version:
        request.session.pop('pending_2fa_user', None)
        return redirect('login')
    form = TwoFactorForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        if user.verify_totp(form.cleaned_data['code']):
            request.session.pop('pending_2fa_user', None)
            request.session.pop('pending_2fa_version', None)
            _start_session(request, user)
            record_audit(request, 'auth.login_2fa', user, 'Ikki faktorli kirish muvaffaqiyatli')
            messages.success(request, f'{user.get_role_display()} roli bilan tizimga kirdingiz.')
            if user.must_change_password:
                return redirect('profile')
            return redirect('dashboard')
        form.add_error('code', 'Kod noto‘g‘ri yoki muddati o‘tgan.')
    return render(request, 'accounts/two_factor.html', {'form': form, 'user': user, 'hide_chrome': True})


@login_required
def logout_view(request):
    if request.method == 'POST':
        LoginSession.objects.filter(user=request.user, session_key=request.session.session_key, revoked_at__isnull=True).update(revoked_at=timezone.now())
        record_audit(request, 'auth.logout', request.user, 'Tizimdan chiqildi')
        auth_logout(request)
        return redirect('login')
    return render(request, 'accounts/logout.html')


@login_required
def profile_view(request):
    profile_form = ProfileForm(instance=request.user)
    password_form = PlatformPasswordChangeForm(request.user)
    change_form = None
    my_change_requests = request.user.change_requests.select_related('requested_class', 'reviewed_by')[:10]
    if request.user.school_id and request.user.role in ('teacher', 'student'):
        change_form = ProfileChangeRequestForm(user=request.user)
    if request.method == 'POST':
        if request.POST.get('form_type') == 'change_request':
            if change_form is None:
                messages.error(request, 'Bu rol uchun sinf/fan so‘rovi mavjud emas.')
                return redirect('profile')
            change_form = ProfileChangeRequestForm(request.POST, user=request.user)
            if change_form.is_valid():
                requested_class = change_form.cleaned_data.get('class_group')
                requested_subjects = list(change_form.cleaned_data.get('subjects') or [])
                change_request = ProfileChangeRequest.objects.create(
                    user=request.user, school=request.user.school,
                    change_class=requested_class is not None,
                    change_subjects=bool(requested_subjects) if request.user.role == 'teacher' else False,
                    requested_class=requested_class,
                    reason=change_form.cleaned_data.get('reason', ''),
                )
                if change_request.change_subjects:
                    change_request.requested_subjects.set(requested_subjects)
                record_audit(request, 'account.change_requested', change_request,
                             f"Sinf/fan o‘zgarishi so‘raldi: {current_class_and_subjects(request.user)}")
                messages.success(request, 'So‘rov yuborildi. Admin yoki direktorlardan biri tasdiqlasa, o‘zgarish qo‘llanadi.')
                return redirect('profile')
        elif request.POST.get('form_type') == 'password':
            password_form = PlatformPasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                user.token_version += 1
                user.must_change_password = False
                user.save(update_fields=['token_version', 'must_change_password', 'updated_at'])
                update_session_auth_hash(request, user)
                request.session['_token_version'] = user.token_version
                LoginSession.objects.filter(user=user).exclude(session_key=request.session.session_key).update(revoked_at=timezone.now())
                messages.success(request, 'Parol yangilandi. Boshqa qurilmalar sessiyasidan chiqildi.')
                record_audit(request, 'account.password_changed', user, 'Parol almashtirildi')
                return redirect('profile')
        else:
            profile_form = ProfileForm(request.POST, request.FILES, instance=request.user)
            # (class/subject changes go through an approved request below)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'Profil ma’lumotlari saqlandi.')
                record_audit(request, 'account.profile_updated', request.user, 'Profil tahrirlandi')
                return redirect('profile')
    return render(request, 'accounts/profile.html', {'profile_form': profile_form, 'password_form': password_form, 'change_form': change_form, 'my_change_requests': my_change_requests})


@login_required
@feature_required('sessions_admin')
def sessions_view(request):
    current = request.user.login_sessions.filter(session_key=request.session.session_key, revoked_at__isnull=True).first()
    if current:
        current.last_seen = timezone.now()
        current.save(update_fields=['last_seen'])
    sessions = request.user.login_sessions.filter(revoked_at__isnull=True).order_by('-last_seen')
    return render(request, 'accounts/sessions.html', {'sessions': sessions})


@login_required
@require_POST
def revoke_session(request, session_id):
    session = get_object_or_404(LoginSession, pk=session_id, user=request.user, revoked_at__isnull=True)
    session.revoked_at = timezone.now()
    session.save(update_fields=['revoked_at'])
    if session.session_key == request.session.session_key:
        auth_logout(request)
        return redirect('login')
    messages.success(request, 'Sessiya bekor qilindi.')
    return redirect('sessions')


@login_required
@require_POST
def logout_all_devices(request):
    request.user.token_version += 1
    request.user.save(update_fields=['token_version', 'updated_at'])
    request.user.login_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
    record_audit(request, 'auth.logout_all', request.user, 'Barcha qurilmalardan chiqildi')
    auth_logout(request)
    messages.success(request, 'Barcha sessiyalar bekor qilindi.')
    return redirect('login')


@role_required('superadmin', 'school_admin')
def users_view(request):
    users = User.objects.select_related('school').all()
    if not request.user.is_superuser:
        users = users.filter(school=request.user.school, role__in=SCHOOL_MANAGED_ROLES)
    users = users.exclude(pk=request.user.pk)
    query = request.GET.get('q', '').strip()
    if query:
        users = users.filter(Q(username__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query))
    role = request.GET.get('role')
    if role:
        users = users.filter(role=role)
    selected_school = request.GET.get('school') or ''
    if request.user.is_superuser and selected_school:
        users = users.filter(school_id=selected_school)
    from apps.schools.models import School
    schools = School.objects.all() if request.user.is_superuser else School.objects.none()
    return render(request, 'accounts/users.html', {'users': users[:300], 'roles': User.Role.choices, 'query': query, 'selected_role': role, 'schools': schools, 'selected_school': selected_school})


@role_required('superadmin', 'school_admin')
def user_create_view(request):
    from apps.schools.models import School
    school = None
    if request.GET.get('school'):
        school = get_object_or_404(School, pk=request.GET['school'])
        if not request.user.is_superuser and school.pk != request.user.school_id:
            raise PermissionDenied
    elif not request.user.is_superuser:
        school = request.user.school
    form = UserCreateForm(request.POST or None, actor=request.user, school=school)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        if not request.user.is_superuser:
            user.school = request.user.school
            user.save(update_fields=['school'])
            # Re-run links against the forced school.
            form.save_teacher_student_links(user)
        record_audit(request, 'user.created', user, f'Foydalanuvchi yaratildi: {user.username}')
        # One-time display of the auto-generated password on the user page.
        request.session[f'generated_password_{user.pk}'] = getattr(form, 'generated_password', '')
        messages.success(request, f'{user.username} yaratildi. Login va parol kartasini oching.')
        return redirect('user_detail', user_id=user.pk)
    return render(request, 'accounts/user_form.html', {'form': form, 'title': 'Yangi foydalanuvchi', 'school': school})


@role_required('superadmin', 'school_admin')
def user_detail_view(request, user_id):
    """Clicking a user opens their card: login/passwords, role editing, links."""
    user = get_object_or_404(User.objects.select_related('school'), pk=user_id)
    if not can_manage_user(request.user, user) and user.pk != request.user.pk:
        # A superadmin manages everyone; a director only their own school.
        if not request.user.is_superuser:
            raise PermissionDenied
    generated_password = request.session.pop(f'generated_password_{user.pk}', '')
    edit_form = UserEditForm(instance=user, actor=request.user)
    if request.method == 'POST':
        edit_form = UserEditForm(request.POST, instance=user, actor=request.user)
        if edit_form.is_valid():
            target = edit_form.save()
            if not request.user.is_superuser:
                target.school = request.user.school
                target.save(update_fields=['school'])
            if target.role == 'teacher':
                from apps.schools.models import TeacherAssignment
                class_group = edit_form.cleaned_data.get('class_group')
                subjects = list(edit_form.cleaned_data.get('subjects') or [])
                if subjects:
                    TeacherAssignment.objects.filter(teacher=target).exclude(subject__in=subjects).delete()
                    for subject in subjects:
                        TeacherAssignment.objects.get_or_create(
                            teacher=target, subject=subject,
                            defaults={'class_group': class_group},
                        )
                    if class_group is not None:
                        TeacherAssignment.objects.filter(teacher=target, subject__in=subjects).update(class_group=class_group)
            elif target.role == 'student':
                class_group = edit_form.cleaned_data.get('class_group')
                if class_group is not None and target.school_id == class_group.school_id:
                    from apps.schools.models import Enrollment
                    Enrollment.objects.update_or_create(
                        student=target, academic_year=class_group.academic_year,
                        defaults={'class_group': class_group, 'is_active': True},
                    )
            record_audit(request, 'user.edited', target, f'Foydalanuvchi tahrirlandi: {target.username} ({target.get_role_display()})')
            messages.success(request, 'Foydalanuvchi saqlandi.')
            return redirect('user_detail', user_id=target.pk)
    assignments = user.teacher_assignments.select_related('subject', 'class_group') if user.role == 'teacher' else []
    enrollments = user.enrollments.select_related('class_group', 'academic_year') if user.role == 'student' else []
    recent_attempts = user.exam_attempts.select_related('exam')[:10] if user.role == 'student' else []
    return render(request, 'accounts/user_detail.html', {
        'target_user': user, 'edit_form': edit_form,
        'generated_password': generated_password,
        'assignments': assignments, 'enrollments': enrollments,
        'recent_attempts': recent_attempts,
    })


@role_required('superadmin', 'school_admin')
@feature_required('change_requests')
def change_requests_view(request):
    """Admin and directors review class/subject change requests.

    Approval by either the superadmin or the school director applies the
    change immediately.
    """
    requests_qs = ProfileChangeRequest.objects.select_related('user', 'school', 'requested_class', 'reviewed_by').prefetch_related('requested_subjects')
    if not request.user.is_superuser:
        requests_qs = requests_qs.filter(school=request.user.school)
    status = request.GET.get('status')
    if status:
        requests_qs = requests_qs.filter(status=status)
    return render(request, 'accounts/change_requests.html', {
        'change_requests': requests_qs[:200], 'selected_status': status,
        'statuses': ProfileChangeRequest.Status.choices,
    })


@role_required('superadmin', 'school_admin')
@require_POST
@feature_required('change_requests')
def change_request_review(request, request_id):
    change_request = get_object_or_404(ProfileChangeRequest, pk=request_id)
    if not change_request.can_be_reviewed_by(request.user):
        raise PermissionDenied
    decision = request.POST.get('decision')
    if decision == 'approve':
        if apply_change_request(change_request, request.user):
            record_audit(request, 'account.change_approved', change_request,
                         f'Sinf/fan o‘zgarishi tasdiqlandi: {change_request.user.username}')
            messages.success(request, 'Tasdiqlandi — o‘zgarish qo‘llandi.')
        else:
            messages.info(request, 'Bu so‘rov allaqachon ko‘rib chiqilgan.')
    elif decision == 'reject':
        if reject_change_request(change_request, request.user):
            record_audit(request, 'account.change_rejected', change_request,
                         f'Sinf/fan so‘rovi rad etildi: {change_request.user.username}')
            messages.success(request, 'So‘rov rad etildi.')
        else:
            messages.info(request, 'Bu so‘rov allaqachon ko‘rib chiqilgan.')
    else:
        messages.error(request, 'Noto‘g‘ri qaror.')
    return redirect('change_requests')


@role_required('superadmin', 'school_admin')
@require_POST
def user_toggle(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if user.pk == request.user.pk:
        messages.error(request, 'O‘z akkauntingizni bloklay olmaysiz.')
        return redirect('users')
    if not can_manage_user(request.user, user):
        raise PermissionDenied
    user.is_active = not user.is_active
    user.save(update_fields=['is_active', 'updated_at'])
    if not user.is_active:
        user.login_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        user.token_version += 1
        user.save(update_fields=['token_version'])
    record_audit(request, 'user.blocked' if not user.is_active else 'user.unblocked', user, f'{user.username} holati o‘zgartirildi')
    return redirect('users')


@role_required('superadmin', 'school_admin')
@require_POST
def user_reset_password(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    if user.pk == request.user.pk:
        messages.error(request, 'O‘z parolingizni profil sahifasida almashtiring.')
        return redirect('profile')
    if not can_manage_user(request.user, user):
        raise PermissionDenied
    temporary_password = secrets.token_urlsafe(12) + '!'
    user.set_password(temporary_password)
    user.must_change_password = True
    user.token_version += 1
    user.save(update_fields=['password', 'must_change_password', 'token_version', 'updated_at'])
    user.login_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
    record_audit(request, 'user.password_reset', user, 'Vaqtinchalik parol yaratildi')
    request.session[f'generated_password_{user.pk}'] = temporary_password
    return redirect('user_detail', user_id=user.pk)


@role_required('superadmin', 'school_admin')
@feature_required('excel_import')
def import_users_view(request):
    """Excel/CSV import with ready logins/passwords (per-row safe)."""
    from django.http import HttpResponse
    form = UserImportForm(request.POST or None, request.FILES or None)
    if not request.user.is_superuser:
        form.fields['school'].queryset = form.fields['school'].queryset.filter(pk=request.user.school_id)
        form.fields['school'].initial = request.user.school
        form.fields['school'].disabled = True
    imported = []  # (user, password, generated)
    errors = []
    if request.method == 'POST' and form.is_valid():
        from .excel_import import import_user_rows, parse_user_rows
        uploaded = form.cleaned_data['file']
        school = request.user.school if not request.user.is_superuser else form.cleaned_data.get('school')
        if not school:
            errors.append('Import uchun maktab tanlang.')
        else:
            rows, parse_errors = parse_user_rows(uploaded)
            errors.extend(parse_errors)
            imported, import_messages = import_user_rows(
                rows, school=school, actor=request.user,
                default_password=form.cleaned_data.get('default_password') or '',
            )
            errors.extend(import_messages)
            for user, _password, _generated in imported:
                record_audit(request, 'user.imported', user, 'Excel/CSV import (tayyor login/parol)')
            if imported:
                messages.success(request, f'{len(imported)} foydalanuvchi bazaga qo‘shildi.')
    return render(request, 'accounts/import_users.html', {'form': form, 'imported': imported, 'errors': errors})


@role_required('superadmin', 'school_admin', 'teacher')
@feature_required('excel_import')
def import_template_view(request):
    """Downloadable ready-made Excel template for user import."""
    from django.http import HttpResponse
    from .excel_import import build_import_template
    content = build_import_template('users')
    response = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="sdc_user_import_template.xlsx"'
    return response


@role_required('superadmin')
@require_POST
def user_delete_view(request, user_id):
    """Permanent delete — superadmin only (cannot delete own account)."""
    user = get_object_or_404(User, pk=user_id)
    if user.pk == request.user.pk:
        messages.error(request, 'O‘z akkauntingizni o‘chira olmaysiz.')
        return redirect('user_detail', user_id=user.pk)
    record_audit(request, 'user.deleted', user, f'Foydalanuvchi butunlay o‘chirildi: {user.username}')
    user.delete()
    messages.success(request, 'Foydalanuvchi butunlay o‘chirildi.')
    return redirect('users')


def _valid_setup_code(user, code):
    now = int(time.time())
    return any(hmac.compare_digest(user.totp_code(now + offset * 30), code) for offset in (-1, 0, 1))


@login_required
@feature_required('two_factor')
def two_factor_setup(request):
    user = request.user
    form = TwoFactorForm(request.POST or None)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'disable':
            if not user.check_password(request.POST.get('current_password', '')):
                messages.error(request, 'Parol noto‘g‘ri.')
            else:
                user.two_factor_enabled = False
                user.two_factor_secret = ''
                user.token_version += 1
                user.save(update_fields=['two_factor_enabled', 'two_factor_secret', 'token_version', 'updated_at'])
                request.session['_token_version'] = user.token_version
                messages.success(request, '2FA o‘chirildi.')
                return redirect('profile')
        elif action == 'enable' and form.is_valid():
            if _valid_setup_code(user, form.cleaned_data['code']):
                user.two_factor_enabled = True
                user.save(update_fields=['two_factor_enabled', 'updated_at'])
                messages.success(request, 'Ikki faktorli autentifikatsiya yoqildi.')
                return redirect('profile')
            form.add_error('code', 'Kod noto‘g‘ri.')
    if not user.two_factor_secret:
        user.generate_two_factor_secret()
        user.save(update_fields=['two_factor_secret', 'updated_at'])
    return render(request, 'accounts/two_factor_setup.html', {'form': form, 'secret': user.two_factor_secret})


def password_reset_request(request):
    form = PasswordResetRequestForm(request.POST or None)
    sent = False
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].lower()
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user:
            raw_token = secrets.token_urlsafe(32)
            PasswordResetToken.objects.create(
                user=user, token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=timezone.now() + timedelta(hours=2),
            )
            reset_url = request.build_absolute_uri(reverse('password_reset_confirm', args=[raw_token]))
            send_mail(
                'School Duel City · Parolni tiklash', f'Parolni qayta tiklash uchun havola: {reset_url}',
                None, [user.email], fail_silently=True,
            )
        # Do not reveal whether an email belongs to an account.
        sent = True
    return render(request, 'accounts/password_reset.html', {'form': form, 'sent': sent, 'hide_chrome': True})


def password_reset_confirm(request, token):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    reset = PasswordResetToken.objects.filter(token_hash=token_hash, used_at__isnull=True, expires_at__gt=timezone.now()).select_related('user').first()
    if not reset:
        return render(request, 'accounts/password_reset_invalid.html', {'hide_chrome': True}, status=400)
    form = PasswordResetConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            reset = PasswordResetToken.objects.select_for_update().get(pk=reset.pk)
            if reset.used_at is not None or reset.expires_at <= timezone.now():
                return render(request, 'accounts/password_reset_invalid.html', {'hide_chrome': True}, status=400)
            user = reset.user
            user.set_password(form.cleaned_data['password1'])
            user.token_version += 1
            user.must_change_password = False
            user.save(update_fields=['password', 'token_version', 'must_change_password', 'updated_at'])
            reset.used_at = timezone.now()
            reset.save(update_fields=['used_at'])
            user.login_sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
            record_audit(request, 'auth.password_reset', user, 'Email orqali parol tiklandi')
        messages.success(request, 'Yangi parol saqlandi. Endi tizimga kiring.')
        return redirect('login')
    return render(request, 'accounts/password_reset_confirm.html', {'form': form, 'hide_chrome': True})


@role_required('superadmin', 'school_admin')
@feature_required('invitations')
def invitation_create_view(request):
    form = InvitationCreateForm(request.POST or None, actor=request.user)
    if request.method == 'POST' and form.is_valid():
        invitation = form.save(commit=False)
        if not request.user.is_superuser:
            invitation.school = request.user.school
        invitation.created_by = request.user
        invitation.save()
        record_audit(request, 'user.invitation_created', invitation.school, f'Taklif kodi: {invitation.code}')
        messages.success(request, 'Taklif kodi yaratildi.')
        return redirect('users')
    return render(request, 'accounts/invitation_form.html', {'form': form, 'title': 'Taklif kodi yaratish'})


def _invitation_role_allowed(invitation):
    if invitation.role not in ALL_ASSIGNABLE_ROLES:
        return False
    if invitation.created_by_id:
        creator = invitation.created_by
        if not creator.is_superuser and (
            creator.role != 'school_admin' or creator.school_id != invitation.school_id
        ):
            return False
        return invitation.role in roles_for_actor(creator)
    # Legacy invitations without an actor are limited to school-level roles.
    return invitation.role in SCHOOL_MANAGED_ROLES


def register_view(request, code):
    if request.user.is_authenticated:
        return redirect('dashboard')
    invitation = get_object_or_404(InvitationCode.objects.select_related('school', 'created_by'), code=code)
    if invitation.used_at or invitation.expires_at <= timezone.now() or not _invitation_role_allowed(invitation):
        return render(request, 'accounts/register_invalid.html', {'hide_chrome': True}, status=400)
    form = InvitationRegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            # Re-check the row inside the transaction so a code cannot be used twice.
            invitation = InvitationCode.objects.select_for_update().get(pk=invitation.pk)
            if invitation.used_at or invitation.expires_at <= timezone.now() or not _invitation_role_allowed(invitation):
                return render(request, 'accounts/register_invalid.html', {'hide_chrome': True}, status=400)
            user = User(
                username=form.cleaned_data['username'], first_name=form.cleaned_data['first_name'],
                last_name=form.cleaned_data['last_name'], email=form.cleaned_data['email'],
                school=invitation.school, role=invitation.role, must_change_password=True,
            )
            user.set_password(form.cleaned_data['password1'])
            user.save()
            invitation.used_by = user
            invitation.used_at = timezone.now()
            invitation.save(update_fields=['used_by', 'used_at'])
            record_audit(request, 'user.invitation_registered', user, 'Taklif kodi bilan ro‘yxatdan o‘tildi')
        messages.success(request, 'Akkaunt yaratildi. Endi tizimga kiring.')
        return redirect('login')
    return render(request, 'accounts/register.html', {'form': form, 'invitation': invitation, 'hide_chrome': True})


# ---------------------------------------------------------------------------
# Stage 7: Top Users / ratings, public profiles, awards.
# ---------------------------------------------------------------------------

def _ranked_users(role=None, query=''):
    from apps.accounts.models import RatingEmojiSettings, User
    users = User.objects.filter(is_active=True).select_related('school').prefetch_related('awards__award')
    if role:
        users = users.filter(role=role)
    if query:
        users = users.filter(
            Q(first_name__icontains=query) | Q(last_name__icontains=query)
            | Q(username__icontains=query) | Q(school__name__icontains=query))
    users = list(users.order_by('-points', 'first_name', 'last_name')[:100])
    settings = RatingEmojiSettings.get_solo()
    for index, user in enumerate(users, start=1):
        user.rank = index
        user.show_awards = bool(user.is_superuser or school_has_feature(user.school, 'awards_layer'))
        user.rank_emoji = settings.emoji_for_rank(index) if user.show_awards else ''
    return users


@login_required
@feature_required('top_users')
def top_users_view(request):
    role = request.GET.get('role', '')
    if role not in ('student', 'teacher'):
        role = ''
    query = (request.GET.get('q') or '').strip()
    users = _ranked_users(role=role or None, query=query)
    return render(request, 'accounts/top_users.html', {
        'users': users, 'selected_role': role, 'query': query,
        'top_title': '🏆 Top o‘qituvchilar' if role == 'teacher' else ('🎓 Top o‘quvchilar' if role == 'student' else '🏆 Top foydalanuvchilar'),
    })


@login_required
@feature_required('top_users')
def public_profile_view(request, user_id):
    from apps.accounts.models import RatingEmojiSettings
    from apps.accounts.services import strongest_subject, user_rank
    from apps.exams.models import ExamAttempt
    from apps.duels.models import DuelMatch
    profile_user = get_object_or_404(
        User.objects.select_related('school').prefetch_related('awards__award'), pk=user_id)
    rank = user_rank(profile_user)
    settings = RatingEmojiSettings.get_solo()
    recent_attempts = (
        ExamAttempt.objects.filter(student=profile_user, status__in=['submitted', 'auto_submitted'])
        .select_related('exam', 'exam__subject').order_by('-submitted_at')[:5])
    duel_wins = DuelMatch.objects.filter(status=DuelMatch.Status.FINISHED, winner=profile_user).count()
    duel_total = DuelMatch.objects.filter(
        status=DuelMatch.Status.FINISHED,
        sessions__user=profile_user).distinct().count()
    show_awards = bool(profile_user.is_superuser or school_has_feature(profile_user.school, 'awards_layer'))
    return render(request, 'accounts/public_profile.html', {
        'profile_user': profile_user,
        'show_awards': show_awards,
        'rank': rank, 'rank_emoji': settings.emoji_for_rank(rank) if (rank and show_awards) else '',
        'strongest': strongest_subject(profile_user),
        'recent_attempts': recent_attempts,
        'duel_wins': duel_wins, 'duel_total': duel_total,
        'is_me': profile_user.pk == request.user.pk,
    })


@feature_required('top_users')
def award_detail_view(request, award_id):
    from apps.accounts.models import Award
    award = get_object_or_404(Award.objects.prefetch_related('recipients__user'), pk=award_id)
    return render(request, 'accounts/award_detail.html', {'award': award})


@role_required('superadmin')
def admin_awards_view(request):
    from apps.accounts.models import Award, RatingEmojiSettings, UserAward
    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'create_award':
            Award.objects.create(
                name=(request.POST.get('name') or '').strip()[:120],
                emoji=(request.POST.get('emoji') or '🏆').strip()[:16],
                description=(request.POST.get('description') or '').strip()[:255],
                points=max(0, int(request.POST.get('points') or 0)))
            messages.success(request, 'Mukofot belgisi yaratildi.')
        elif action == 'assign':
            target = get_object_or_404(User, pk=request.POST.get('user_id'))
            award = get_object_or_404(Award, pk=request.POST.get('award_id'), is_active=True)
            ua, created = UserAward.objects.get_or_create(
                award=award, user=target,
                defaults={'awarded_by': request.user, 'note': (request.POST.get('note') or '')[:255]})
            if created and award.points:
                from apps.accounts.services import award_points
                award_points(target, award.points, 'award', reference=f'award:{award.pk}')
            messages.success(request, f'{award.emoji} {award.name} — {target.display_name} ga berildi.')
        elif action == 'emoji_settings':
            st = RatingEmojiSettings.get_solo()
            st.first = (request.POST.get('emoji_first') or st.first).strip()[:16]
            st.second = (request.POST.get('emoji_second') or st.second).strip()[:16]
            st.third = (request.POST.get('emoji_third') or st.third).strip()[:16]
            st.top_ten = (request.POST.get('emoji_top_ten') or st.top_ten).strip()[:16]
            st.save()
            messages.success(request, 'Reyting emojilari yangilandi.')
        return redirect('admin_awards')
    awards = Award.objects.order_by('name')
    recent = UserAward.objects.select_related('user', 'award', 'awarded_by').order_by('-created_at')[:30]
    emoji_settings = RatingEmojiSettings.get_solo()
    return render(request, 'accounts/admin_awards.html', {
        'awards': awards, 'recent_awards': recent, 'emoji_settings': emoji_settings,
        'users': User.objects.filter(is_active=True).select_related('school').order_by('first_name', 'last_name')[:300],
    })
