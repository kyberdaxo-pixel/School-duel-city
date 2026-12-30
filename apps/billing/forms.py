from django import forms

from .models import Subscription, Payment


class SubscriptionForm(forms.ModelForm):
    class Meta:
        model = Subscription
        fields = ['school', 'plan', 'status', 'base_price', 'student_count', 'starts_at', 'ends_at']
        widgets = {
            'starts_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'ends_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
        }

    def __init__(self, *args, **kwargs):
        actor = kwargs.pop('actor', None)
        super().__init__(*args, **kwargs)
        if actor and not actor.is_superuser and actor.school_id:
            self.fields['school'].queryset = self.fields['school'].queryset.filter(pk=actor.school_id)
            self.fields['school'].initial = actor.school
            self.fields['school'].disabled = True
        if actor and actor.role == 'school_admin' and not actor.is_superuser:
            # A school director requests a subscription; only finance/superuser
            # can mark it paid or move it to another financial status.
            self.fields['status'].choices = [('pending_verification', 'Tasdiqlanmoqda')]
            self.fields['status'].initial = 'pending_verification'
            self.fields['status'].disabled = True

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('starts_at') and cleaned.get('ends_at') and cleaned['starts_at'] >= cleaned['ends_at']:
            self.add_error('ends_at', 'Obuna tugash vaqti boshlanish vaqtidan keyin bo‘lsin.')
        base_price = cleaned.get('base_price')
        if base_price is not None and base_price < 0:
            self.add_error('base_price', 'Asos narx manfiy bo‘lmasligi kerak.')
        return cleaned


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ['subscription', 'amount', 'method', 'receipt_image', 'note']
        widgets = {'note': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        school = kwargs.pop('school', None)
        super().__init__(*args, **kwargs)
        if school:
            self.fields['subscription'].queryset = school.subscriptions.all()

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')
        if amount is not None and amount < 0:
            raise forms.ValidationError('To‘lov summasi manfiy bo‘lmasligi kerak.')
        return amount
