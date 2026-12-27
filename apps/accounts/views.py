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
from apps.core.services import client_ip, record_audit
from .forms import (
    ProfileForm, PlatformPasswordChangeForm, UserCreateForm, UserImportForm,
    TwoFactorForm, PasswordResetRequestForm, PasswordResetConfirmForm,
    InvitationCreateForm, InvitationRegisterForm,
)
from .models import User, LoginSession, PasswordResetToken, InvitationCode
from .rbac import can_manage_user, roles_for_actor, SCHOOL_MANAGED_ROLES, ALL_ASSIGNABLE_ROLES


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
    if request.method == 'POST':
        if request.POST.get('form_type') == 'password':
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
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'Profil ma’lumotlari saqlandi.')
                record_audit(request, 'account.profile_updated', request.user, 'Profil tahrirlandi')
                return redirect('profile')
    return render(request, 'accounts/profile.html', {'profile_form': profile_form, 'password_form': password_form})


@login_required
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
    return render(request, 'accounts/users.html', {'users': users[:200], 'roles': User.Role.choices, 'query': query, 'selected_role': role})


@role_required('superadmin', 'school_admin')
def user_create_view(request):
    form = UserCreateForm(request.POST or None, actor=request.user)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        if not request.user.is_superuser:
            user.school = request.user.school
            user.save(update_fields=['school'])
        record_audit(request, 'user.created', user, f'Foydalanuvchi yaratildi: {user.username}')
        messages.success(request, f'{user.username} yaratildi. Parolni unga bering.')
        return redirect('users')
    return render(request, 'accounts/user_form.html', {'form': form, 'title': 'Yangi foydalanuvchi'})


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
    return render(request, 'accounts/temporary_password.html', {'user': user, 'temporary_password': temporary_password})


@role_required('superadmin', 'school_admin')
def import_users_view(request):
    form = UserImportForm(request.POST or None)
    if not request.user.is_superuser:
        form.fields['school'].queryset = form.fields['school'].queryset.filter(pk=request.user.school_id)
        form.fields['school'].initial = request.user.school
        form.fields['school'].disabled = True
    imported = []
    errors = []
    if request.method == 'POST' and form.is_valid():
        uploaded = form.cleaned_data['file']
        school = request.user.school if not request.user.is_superuser else form.cleaned_data.get('school')
        if not school:
            errors.append('Import uchun maktab tanlang.')
        try:
            if uploaded.name.lower().endswith('.xlsx'):
                from openpyxl import load_workbook
                workbook = load_workbook(io.BytesIO(uploaded.read()), read_only=True, data_only=True)
                rows = list(workbook.active.iter_rows(values_only=True))
                headers = [str(value or '').strip() for value in rows[0]]
                data = [dict(zip(headers, row)) for row in rows[1:]]
            else:
                data = list(csv.DictReader(io.StringIO(uploaded.read().decode('utf-8-sig'))))
            for index, row in enumerate(data, start=2):
                username = str(row.get('username') or '').strip()
                if not username:
                    errors.append(f'{index}-qatorda username bo‘sh.')
                    continue
                role = str(row.get('role') or 'student').strip()
                allowed_roles = roles_for_actor(request.user)
                if role not in allowed_roles:
                    errors.append(f'{index}-qatorda rol noto‘g‘ri: {role}')
                    continue
                if User.objects.filter(username__iexact=username).exists():
                    errors.append(f'{index}-qatorda {username} allaqachon mavjud.')
                    continue
                password = str(row.get('password') or '').strip() or form.cleaned_data.get('default_password') or secrets.token_urlsafe(12) + '!'
                try:
                    validate_password(password)
                except DjangoValidationError as exc:
                    errors.append(f'{index}-qatorda parol talabga mos emas: {"; ".join(exc.messages)}')
                    continue
                user = User(
                    username=username,
                    first_name=str(row.get('first_name') or '').strip(),
                    last_name=str(row.get('last_name') or '').strip(),
                    email=str(row.get('email') or '').strip(),
                    role=role, school=school, must_change_password=True,
                )
                user.set_password(password)
                user.save()
                imported.append((user.username, password))
                record_audit(request, 'user.imported', user, 'CSV/XLSX import')
        except Exception as exc:
            errors.append(str(exc))
    return render(request, 'accounts/import_users.html', {'form': form, 'imported': imported, 'errors': errors})


def _valid_setup_code(user, code):
    now = int(time.time())
    return any(hmac.compare_digest(user.totp_code(now + offset * 30), code) for offset in (-1, 0, 1))


@login_required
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
