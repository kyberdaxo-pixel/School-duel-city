from django import forms
from apps.schools.models import Subject
from .models import Exam, Question, AbsenceExcuse


class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = ['academic_year', 'subject', 'class_group', 'title', 'description', 'starts_at', 'ends_at', 'duration_minutes', 'shuffle_questions', 'shuffle_options', 'max_attempts', 'passing_score']
        widgets = {
            'starts_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'ends_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            self.fields['academic_year'].queryset = school.academic_years.all()
            self.fields['subject'].queryset = Subject.catalog_for_school(school)
            self.fields['class_group'].queryset = school.classes.all()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('starts_at') and cleaned.get('ends_at') and cleaned['starts_at'] >= cleaned['ends_at']:
            self.add_error('ends_at', 'Tugash vaqti boshlanish vaqtidan keyin bo‘lishi kerak.')
        class_group = cleaned.get('class_group')
        academic_year = cleaned.get('academic_year')
        if class_group and academic_year and class_group.academic_year_id != academic_year.id:
            self.add_error('class_group', 'Sinf tanlangan o‘quv yiliga tegishli bo‘lishi kerak.')
        if cleaned.get('duration_minutes') is not None and cleaned.get('duration_minutes') < 1:
            self.add_error('duration_minutes', 'Imtihon davomiyligi kamida 1 daqiqa bo‘lsin.')
        if cleaned.get('max_attempts') is not None and cleaned.get('max_attempts') < 1:
            self.add_error('max_attempts', 'Urinish limiti kamida 1 bo‘lsin.')
        passing = cleaned.get('passing_score')
        if passing is not None and not 0 <= passing <= 100:
            self.add_error('passing_score', 'O‘tish ball 0 dan 100 gacha bo‘lsin.')
        return cleaned


class AbsenceExcuseForm(forms.ModelForm):
    class Meta:
        model = AbsenceExcuse
        fields = ['reason', 'document']
        widgets = {'reason': forms.Textarea(attrs={'rows': 4})}


class QuestionForm(forms.ModelForm):
    options = forms.CharField(label='Javob variantlari (har birida yangi qator)', widget=forms.Textarea(attrs={'rows': 5}), required=False)
    correct_options = forms.CharField(label='To‘g‘ri variantlar raqami (masalan: 1,3)', required=False)

    class Meta:
        model = Question
        fields = ['text', 'image', 'kind', 'points', 'order', 'correct_numeric_answer', 'explanation']
        widgets = {'text': forms.Textarea(attrs={'rows': 4}), 'explanation': forms.Textarea(attrs={'rows': 2})}

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get('kind')
        if kind in ('single', 'multiple'):
            options = [line.strip() for line in (cleaned.get('options') or '').splitlines() if line.strip()]
            if not options:
                self.add_error('options', 'Ko‘p tanlovli savol uchun variantlar kiriting.')
                return cleaned
            try:
                correct_numbers = {
                    int(value.strip()) for value in (cleaned.get('correct_options') or '').split(',')
                    if value.strip()
                }
            except (TypeError, ValueError):
                self.add_error('correct_options', 'To‘g‘ri variant raqamlarini vergul bilan kiriting.')
                return cleaned
            if not correct_numbers or any(number < 1 or number > len(options) for number in correct_numbers):
                self.add_error('correct_options', 'To‘g‘ri variant raqami variantlar oralig‘ida bo‘lsin.')
            if kind == 'single' and len(correct_numbers) != 1:
                self.add_error('correct_options', 'Bir javobli savolga bitta to‘g‘ri variant belgilang.')
        if cleaned.get('points') is not None and cleaned.get('points') < 1:
            self.add_error('points', 'Savol ball kamida 1 bo‘lsin.')
        if kind == 'numeric' and not cleaned.get('correct_numeric_answer'):
            self.add_error('correct_numeric_answer', 'To‘g‘ri javobni kiriting.')
        return cleaned
