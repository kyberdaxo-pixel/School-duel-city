from datetime import timedelta

from django import forms
from django.contrib.auth.forms import PasswordChangeForm as DjangoPasswordChangeForm
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone

from apps.schools.models import ClassGroup, School, Subject
from .models import ProfileChangeRequest, User, InvitationCode
from .services import generate_temporary_password
from .rbac import roles_for_actor


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'phone', 'telegram_username', 'telegram_chat_id', 'language', 'timezone', 'avatar']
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
    """Admin/director creates a user.

    The password may be left blank: the platform then auto-generates a
    strong random login password and shows it once on the user page.
    For teachers an extra section (subjects + optional class) is revealed
    by the role picker in the browser; a missing class never errors.
    """
    password1 = forms.CharField(label='Parol (bo‘sh qoldirilsa avtomatik yaratiladi)', widget=forms.PasswordInput, required=False)
    password2 = forms.CharField(label='Parolni takrorlang', widget=forms.PasswordInput, required=False)
    subjects = forms.ModelMultipleChoiceField(
        label='Fanlar (faqat ustoz uchun, bir nechta tanlash mumkin)',
        queryset=Subject.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text='Ustoz bir nechta fanga biriktirilishi mumkin.',
    )
    class_group = forms.ModelChoiceField(
        label='Sinf (ixtiyoriy — biriktirilmasa xato bermaydi)',
        queryset=ClassGroup.objects.none(), required=False,
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'phone', 'telegram_chat_id', 'role', 'school', 'is_active']

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        school = kwargs.pop('school', None)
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
                school = school or actor.school
        if school is not None:
            self.fields['class_group'].queryset = ClassGroup.objects.filter(school=school, is_archived=False)
            self.fields['subjects'].queryset = Subject.catalog_for_school(school)
            if not self.fields['school'].disabled:
                self.fields['school'].initial = school

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get('password1') or ''
        password2 = cleaned.get('password2') or ''
        if password1 != password2:
            self.add_error('password2', 'Parollar bir xil emas.')
        if password1:
            try:
                validate_password(password1)
            except forms.ValidationError as exc:
                if hasattr(exc, 'messages'):
                    for message in exc.messages:
                        self.add_error('password1', message)
                else:
                    self.add_error('password1', exc)
        if cleaned.get('role') != 'teacher':
            cleaned['subjects'] = Subject.objects.none()
        else:
            # Optional class: validate the chosen class belongs to the school.
            class_group = cleaned.get('class_group')
            school = cleaned.get('school')
            if class_group and school and class_group.school_id != school.pk:
                self.add_error('class_group', 'Sinf tanlangan maktabga tegishli bo‘lsin.')
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        password = self.cleaned_data.get('password1') or generate_temporary_password()
        self.generated_password = password
        user.set_password(password)
        user.must_change_password = True
        if commit:
            user.save()
            self.save_teacher_student_links(user)
        return user

    def save_teacher_student_links(self, user):
        """Subjects/class for a teacher (class optional), class for a student."""
        role = self.cleaned_data.get('role')
        school = user.school
        if role == 'teacher':
            from apps.schools.models import TeacherAssignment
            class_group = self.cleaned_data.get('class_group')
            for subject in self.cleaned_data.get('subjects') or []:
                TeacherAssignment.objects.get_or_create(
                    teacher=user, subject=subject,
                    defaults={'class_group': class_group},
                )
        elif role == 'student':
            class_group = self.cleaned_data.get('class_group')
            if class_group is not None and school is not None and class_group.school_id == school.pk:
                from apps.schools.models import Enrollment
                Enrollment.objects.update_or_create(
                    student=user, academic_year=class_group.academic_year,
                    defaults={'class_group': class_group, 'is_active': True},
                )


class UserEditForm(forms.ModelForm):
    """Edit a user from the admin panel, including the role."""

    subjects = forms.ModelMultipleChoiceField(
        label='Fanlar (faqat ustoz uchun)', queryset=Subject.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    class_group = forms.ModelChoiceField(
        label='Sinf (ixtiyoriy)', queryset=ClassGroup.objects.none(), required=False,
    )

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'phone', 'telegram_chat_id', 'role', 'school', 'is_active']

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        super().__init__(*args, **kwargs)
        school = self.instance.school if self.instance.pk else None
        if actor:
            allowed = roles_for_actor(actor)
            self.fields['role'].choices = [
                c for c in self.fields['role'].choices if c[0] in allowed or c[0] == self.instance.role
            ]
            if not actor.is_superuser:
                self.fields['school'].disabled = True
                self.fields['school'].queryset = self.fields['school'].queryset.filter(pk=actor.school_id)
                school = school or actor.school
        if school is not None:
            self.fields['class_group'].queryset = ClassGroup.objects.filter(school=school, is_archived=False)
            self.fields['subjects'].queryset = Subject.catalog_for_school(school)
        if self.instance.pk and self.instance.role == 'teacher':
            self.fields['subjects'].initial = list(
                self.instance.teacher_assignments.values_list('subject_id', flat=True))
            first_assignment = self.instance.teacher_assignments.exclude(class_group__isnull=True).first()
            if first_assignment:
                self.fields['class_group'].initial = first_assignment.class_group_id


class ProfileChangeRequestForm(forms.Form):
    """Teacher/student asks admin or director to change class and/or subjects."""
    class_group = forms.ModelChoiceField(label='Yangi sinf', queryset=ClassGroup.objects.none(), required=False)
    subjects = forms.ModelMultipleChoiceField(
        label='Yangi fanlar', queryset=Subject.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    reason = forms.CharField(label='Sababi (ixtiyoriy)', widget=forms.Textarea(attrs={'rows': 3}), required=False)

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user')
        super().__init__(*args, **kwargs)
        school = user.school
        if school is not None:
            self.fields['class_group'].queryset = ClassGroup.objects.filter(school=school, is_archived=False)
            self.fields['subjects'].queryset = Subject.catalog_for_school(school)
        if user.role != 'teacher':
            self.fields['subjects'].required = False
            self.fields['subjects'].widget = forms.HiddenInput()

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('class_group') and not cleaned.get('subjects'):
            self.add_error(None, 'Kamida sinf yoki fan tanlang.')
        return cleaned


class UserImportForm(forms.Form):
    file = forms.FileField(label='CSV yoki XLSX fayl', help_text='username, password, first_name, last_name, role, class_name, subjects, email — tayyor login/parollar ham bo‘lishi mumkin')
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
