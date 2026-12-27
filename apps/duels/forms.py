from django import forms

from .models import Duel, DuelEntry, LeagueSeason, DuelAppeal


class DuelForm(forms.ModelForm):
    class Meta:
        model = Duel
        fields = ['name', 'challenger_school', 'opponent_school', 'class_group', 'season', 'format', 'status', 'starts_at', 'ends_at', 'description']
        widgets = {
            'starts_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'ends_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'description': forms.Textarea(attrs={'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            self.fields['challenger_school'].queryset = self.fields['challenger_school'].queryset.filter(pk=school.pk)
            self.fields['challenger_school'].initial = school
            self.fields['class_group'].queryset = school.classes.all()

    def clean(self):
        cleaned = super().clean()
        challenger = cleaned.get('challenger_school')
        opponent = cleaned.get('opponent_school')
        class_group = cleaned.get('class_group')
        duel_format = cleaned.get('format')
        if challenger and opponent and challenger == opponent:
            self.add_error('opponent_school', 'Raqib maktab boshqa bo‘lishi kerak.')
        if class_group and challenger and class_group.school_id != challenger.id:
            self.add_error('class_group', 'Sinf challenger maktabiga tegishli bo‘lsin.')
        if duel_format == Duel.Format.CLASS and not class_group:
            self.add_error('class_group', 'Sinf formatida sinf tanlanishi shart.')
        if duel_format == Duel.Format.LEAGUE and not cleaned.get('season'):
            self.add_error('season', 'Liga formatida mavsum tanlanishi shart.')
        if cleaned.get('starts_at') and cleaned.get('ends_at') and cleaned['starts_at'] >= cleaned['ends_at']:
            self.add_error('ends_at', 'Tugash vaqti boshlanish vaqtidan keyin bo‘lsin.')
        return cleaned


class LeagueSeasonForm(forms.ModelForm):
    class Meta:
        model = LeagueSeason
        fields = ['name', 'start_date', 'end_date', 'status']
        widgets = {'start_date': forms.DateInput(attrs={'type': 'date'}), 'end_date': forms.DateInput(attrs={'type': 'date'})}

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('start_date') and cleaned.get('end_date') and cleaned['start_date'] > cleaned['end_date']:
            self.add_error('end_date', 'Mavsum tugash sanasi boshlanish sanasidan oldin bo‘lmasligi kerak.')
        return cleaned


class DuelAppealForm(forms.ModelForm):
    class Meta:
        model = DuelAppeal
        fields = ['reason']
        widgets = {'reason': forms.Textarea(attrs={'rows': 4})}


class DuelEntryForm(forms.ModelForm):
    class Meta:
        model = DuelEntry
        fields = ['school', 'class_group', 'average_score', 'attendance_percent', 'elo_before']

    def clean_attendance_percent(self):
        value = self.cleaned_data.get('attendance_percent')
        if value is not None and not 0 <= value <= 100:
            raise forms.ValidationError('Qatnashuv foizi 0 dan 100 gacha bo‘lsin.')
        return value
