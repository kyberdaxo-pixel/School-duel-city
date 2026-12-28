from django import forms
from .models import School, SchoolSettings, ClassGroup, Subject, AcademicYear, Enrollment, TeacherAssignment, ParentLink


class SchoolSettingsForm(forms.ModelForm):
    class Meta:
        model = SchoolSettings
        fields = ['exam_start_time', 'exam_end_time', 'min_passing_percent', 'attendance_threshold', 'attendance_penalty', 'allow_excused_absence', 'session_duration_minutes', 'password_min_length', 'export_enabled', 'notify_exam_start', 'notify_attendance', 'notify_exports', 'notify_duels']
        widgets = {'exam_start_time': forms.TimeInput(attrs={'type': 'time'}), 'exam_end_time': forms.TimeInput(attrs={'type': 'time'})}

    def clean(self):
        cleaned = super().clean()
        threshold = cleaned.get('attendance_threshold')
        if threshold is not None and not 0 <= threshold <= 100:
            self.add_error('attendance_threshold', 'Qatnashuv chegarasi 0 dan 100 gacha bo‘lsin.')
        start = cleaned.get('exam_start_time')
        end = cleaned.get('exam_end_time')
        if start and end and start >= end:
            self.add_error('exam_end_time', 'Imtihon tugash vaqti boshlanish vaqtidan keyin bo‘lsin.')
        penalty = cleaned.get('attendance_penalty')
        if penalty is not None and not 0 <= penalty <= 100:
            self.add_error('attendance_penalty', 'Penalty foizi 0 dan 100 gacha bo‘lsin.')
        passing = cleaned.get('min_passing_percent')
        if passing is not None and not 0 <= passing <= 100:
            self.add_error('min_passing_percent', 'O‘tish ball 0 dan 100 gacha bo‘lsin.')
        if cleaned.get('session_duration_minutes') is not None and cleaned.get('session_duration_minutes') < 1:
            self.add_error('session_duration_minutes', 'Sessiya davomiyligi kamida 1 daqiqa bo‘lsin.')
        if cleaned.get('password_min_length') is not None and cleaned.get('password_min_length') < 8:
            self.add_error('password_min_length', 'Parol uzunligi kamida 8 belgi bo‘lsin.')
        return cleaned


class SchoolForm(forms.ModelForm):
    class Meta:
        model = School
        fields = ['name', 'official_name', 'code', 'logo', 'address', 'phone', 'signature_text', 'stamp_text', 'tariff', 'rating', 'map_x', 'map_y', 'is_active']


class ClassGroupForm(forms.ModelForm):
    """Create a class: pick the school, grade number (1-11) and class name."""
    class Meta:
        model = ClassGroup
        fields = ['school', 'academic_year', 'grade', 'name']
        labels = {
            'school': 'Maktab',
            'academic_year': 'O‘quv yili',
            'grade': 'Nechanchi sinf (1–11)',
            'name': 'Sinf nomi',
        }
        help_texts = {
            'name': 'Masalan: 9-A, 10-B, 11-A',
            'grade': 'Sinfning raqami — nechanchi sinfligini tanlang',
        }
        widgets = {'grade': forms.NumberInput(attrs={'min': 1, 'max': 11, 'placeholder': '9'})}

    school = forms.ModelChoiceField(label='Maktab', queryset=School.objects.all(), required=True)

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if actor is not None and not actor.is_superuser:
            # Directors only ever create classes in their own school.
            self.fields['school'].queryset = School.objects.filter(pk=actor.school_id)
            self.fields['school'].initial = actor.school
            self.fields['school'].disabled = True
            self.fields['academic_year'].queryset = AcademicYear.objects.filter(school=actor.school)
            school = actor.school
        elif school is not None:
            self.fields['school'].initial = school
            self.fields['academic_year'].queryset = AcademicYear.objects.filter(school=school)
        if school is not None and self.instance.pk:
            selected_school = self.instance.school
            self.fields['academic_year'].queryset = AcademicYear.objects.filter(school=selected_school)

    def clean_grade(self):
        grade = self.cleaned_data.get('grade')
        if grade is not None and not 1 <= grade <= 11:
            raise forms.ValidationError('Sinf raqami 1 dan 11 gacha bo‘lsin.')
        return grade

    def clean(self):
        cleaned = super().clean()
        school = cleaned.get('school')
        year = cleaned.get('academic_year')
        if school and year and year.school_id != school.pk:
            self.add_error('academic_year', 'O‘quv yili tanlangan maktabga tegishli bo‘lsin.')
        return cleaned


class EnrollmentForm(forms.ModelForm):
    class Meta:
        model = Enrollment
        fields = ['student', 'class_group', 'academic_year', 'is_active']

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            from apps.accounts.models import User
            self.fields['student'].queryset = User.objects.filter(role='student', school=school)
            self.fields['class_group'].queryset = school.classes.all()
            self.fields['academic_year'].queryset = school.academic_years.all()

    def clean(self):
        cleaned = super().clean()
        student = cleaned.get('student')
        class_group = cleaned.get('class_group')
        academic_year = cleaned.get('academic_year')
        if student and class_group and student.school_id != class_group.school_id:
            self.add_error('student', 'Maktab mos kelmasligi kerak.')
        if class_group and academic_year and class_group.academic_year_id != academic_year.id:
            self.add_error('class_group', 'Sinf tanlangan o‘quv yiliga tegishli bo‘lsin.')
        if class_group and academic_year and class_group.school_id != academic_year.school_id:
            self.add_error('academic_year', 'Sinf va o‘quv yili bir xil maktabga tegishli bo‘lsin.')
        if student and academic_year and student.school_id != academic_year.school_id:
            self.add_error('student', 'O‘quvchi va o‘quv yili bir xil maktabga tegishli bo‘lsin.')
        return cleaned


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ['name', 'code']


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ['name', 'start_date', 'end_date', 'is_current']
        widgets = {'start_date': forms.DateInput(attrs={'type': 'date'}), 'end_date': forms.DateInput(attrs={'type': 'date'})}

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('start_date') and cleaned.get('end_date') and cleaned['start_date'] > cleaned['end_date']:
            self.add_error('end_date', 'O‘quv yilining tugash sanasi boshlanish sanasidan oldin bo‘lmasligi kerak.')
        return cleaned


class TeacherAssignmentForm(forms.ModelForm):
    class Meta:
        model = TeacherAssignment
        fields = ['teacher', 'class_group', 'subject']

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            from apps.accounts.models import User
            self.fields['teacher'].queryset = User.objects.filter(role='teacher', school=school)
            self.fields['class_group'].queryset = school.classes.all()
            self.fields['subject'].queryset = Subject.catalog_for_school(school)

    def clean(self):
        cleaned = super().clean()
        teacher = cleaned.get('teacher')
        class_group = cleaned.get('class_group')
        subject = cleaned.get('subject')
        if teacher and class_group and teacher.school_id != class_group.school_id:
            self.add_error('teacher', 'Ustoz va sinf bir xil maktabga tegishli bo‘lsin.')
        if class_group and subject and class_group.school_id != subject.school_id:
            self.add_error('subject', 'Fan va sinf bir xil maktabga tegishli bo‘lsin.')
        return cleaned


class ParentLinkForm(forms.ModelForm):
    class Meta:
        model = ParentLink
        fields = ['parent', 'student']

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            from apps.accounts.models import User
            self.fields['parent'].queryset = User.objects.filter(role='parent', school=school)
            self.fields['student'].queryset = User.objects.filter(role='student', school=school)

    def clean(self):
        cleaned = super().clean()
        parent = cleaned.get('parent')
        student = cleaned.get('student')
        if parent and student:
            if parent.school_id != student.school_id:
                self.add_error('student', 'Maktab mos kelmasligi kerak.')
            if parent.pk == student.pk:
                self.add_error('student', 'Bir xil akkaunt tanlangan.')
        return cleaned


class AddStudentForm(forms.Form):
    """Teacher manually adds a student to his class."""
    first_name = forms.CharField(label='Ism', max_length=150)
    last_name = forms.CharField(label='Familiya', max_length=150, required=False)
    username = forms.CharField(label='Login (bo‘sh bo‘lsa avtomatik)', max_length=150, required=False)
    email = forms.EmailField(label='Email (ixtiyoriy)', required=False)

    def clean_username(self):
        username = (self.cleaned_data.get('username') or '').strip()
        if username:
            from apps.accounts.models import User
            if User.objects.filter(username__iexact=username).exists():
                raise forms.ValidationError('Bu login allaqachon band.')
        return username


class ClassImportForm(forms.Form):
    file = forms.FileField(label='Excel (.xlsx) yoki CSV fayl')
    help_text = 'Ustunlar: first_name, last_name (yoki ism, familiya), username, email'
