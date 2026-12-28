from django import forms

from apps.core.models import PlatformText


class PlatformTextForm(forms.ModelForm):
    class Meta:
        model = PlatformText
        fields = ['announcement_title', 'announcement_body', 'terms_body', 'privacy_body']
        widgets = {
            'announcement_title': forms.TextInput(attrs={'class': 'input', 'placeholder': 'E’lon sarlavhasi'}),
            'announcement_body': forms.Textarea(attrs={'class': 'input', 'rows': 6, 'placeholder': 'Kirishda barcha foydalanuvchilarga ko‘rsatiladigan e’lon matni...'}),
            'terms_body': forms.Textarea(attrs={'class': 'input', 'rows': 14}),
            'privacy_body': forms.Textarea(attrs={'class': 'input', 'rows': 14}),
        }
        labels = {
            'announcement_title': 'E’lon sarlavhasi',
            'announcement_body': 'E’lon matni',
            'terms_body': 'Platforma shartlari (matn)',
            'privacy_body': 'Maxfiylik siyosati (matn)',
        }
