from datetime import timedelta

from django import forms
from django.contrib.auth.forms import PasswordChangeForm as DjangoPasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone

from apps.schools.models import School
from .models import User, InvitationCode
from .rbac import roles_for_actor


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'phone', 'telegram_username', 'language', 'timezone', 'avatar']
        widgets = {
            'language': forms.Select(choices=[('uz_lat', 'O‘zbekcha (lotin)'), ('uz_cyr', 'O‘zbekcha (kirill)'), ('ru', 'Русский'), ('en', 'English')]),
            'timezone': forms.Select(choices=[('Asia/Tashkent', 'Toshkent (UTC+5)'), ('UTC', 'UTC'), ('Europe/Moscow', 'Moskva')]),
        }


class PlatformPasswordChangeForm(DjangoPasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['old_password'].label = 'Hozirgi parol'
        self.fields['new_password1'].label = 'Yangi parol'
        self.fields['new_password2'].label = 'Yangi parol (takror)'


class UserCreateForm(forms.ModelForm):
    password1 = forms.CharField(label='Parol', widget=forms.PasswordInput, validators=[validate_password])
    password2 = forms.CharField(label='Parolni takrorlang', widget=forms.PasswordInput)

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'role', 'school', 'is_active']

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        super().__init__(*args, **kwargs)
        if actor:
            allowed_roles = roles_for_actor(actor)
            self.fields['role'].choices = [
                choice for choice in self.fields['role'].choices if choice[0] in allowed_roles
            ]
            if not actor.is_superuser:
                self.fields['school'].queryset = self.fields['school'].queryset.filter(pk=actor.school_id)
                self.fields['school'].initial = actor.school
                self.fields['school'].disabled = True

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('password1') != cleaned.get('password2'):
            self.add_error('password2', 'Parollar bir xil emas.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password1'])
        user.must_change_password = True
        if commit:
            user.save()
        return user


class UserImportForm(forms.Form):
    file = forms.FileField(label='CSV yoki XLSX fayl', help_text='username, first_name, last_name, role, email ustunalari kerak')
    school = forms.ModelChoiceField(label='Maktab', queryset=School.objects.all(), required=False)
    default_password = forms.CharField(label='Barcha uchun vaqtinchalik parol (ixtiyoriy)', widget=forms.PasswordInput, required=False, help_text='Bo‘sh qoldirilsa, har bir akkaunt uchun alohida parol generatsiya qilinadi.')

    def clean_default_password(self):
        password = self.cleaned_data.get('default_password')
        if password:
            validate_password(password)
        return password


class PasswordResetRequestForm(forms.Form):
    email = forms.EmailField(label='Akkauntga biriktirilgan email')


class PasswordResetConfirmForm(forms.Form):
    password1 = forms.CharField(label='Yangi parol', widget=forms.PasswordInput, validators=[validate_password])
    password2 = forms.CharField(label='Yangi parol (takror)', widget=forms.PasswordInput)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('password1') != cleaned.get('password2'):
            self.add_error('password2', 'Parollar bir xil emas.')
        return cleaned


class InvitationCreateForm(forms.ModelForm):
    class Meta:
        model = InvitationCode
        fields = ['school', 'code', 'role', 'expires_at']
        widgets = {'expires_at': forms.DateTimeInput(attrs={'type': 'datetime-local'})}

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields['expires_at'].initial = timezone.now() + timedelta(days=7)
        if actor:
            allowed_roles = roles_for_actor(actor)
            self.fields['role'].choices = [
                choice for choice in self.fields['role'].choices if choice[0] in allowed_roles
            ]
            if not actor.is_superuser:
                self.fields['school'].queryset = self.fields['school'].queryset.filter(pk=actor.school_id)
                self.fields['school'].initial = actor.school
                self.fields['school'].disabled = True


class InvitationRegisterForm(forms.Form):
    username = forms.CharField(label='Foydalanuvchi nomi', max_length=150)
    first_name = forms.CharField(label='Ism', max_length=150)
    last_name = forms.CharField(label='Familiya', max_length=150, required=False)
    email = forms.EmailField(label='Email', required=False)
    password1 = forms.CharField(label='Parol', widget=forms.PasswordInput, validators=[validate_password])
    password2 = forms.CharField(label='Parolni takrorlang', widget=forms.PasswordInput)

    def clean_username(self):
        username = self.cleaned_data['username']
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('Bu foydalanuvchi nomi allaqachon band.')
        return username

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('password1') != cleaned.get('password2'):
            self.add_error('password2', 'Parollar bir xil emas.')
        return cleaned


class TwoFactorForm(forms.Form):
    code = forms.RegexField(label='6 xonali kod', regex=r'^\d{6}$', max_length=6, min_length=6)
