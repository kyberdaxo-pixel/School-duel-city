"""Platform-wide texts managed by the superadmin.

* ``PlatformText`` — singleton holding the announcement shown after login
  and the platform terms / privacy policy texts. Versions are bumped when
  a body changes so users re-acknowledge updated texts.
* ``TextAcknowledgement`` — per-user record of which version was accepted.
"""
from django.db import models

DEFAULT_TERMS = """1. UMUMIY QOIDALAR
School Duel City platformasidan («Platforma») foydalanish orqali siz ushbu Foydalanish shartlariga to‘liq rozilik bildirasiz. Platformaga kirish va har bir kirishda ushbu shartlarni qabul qilganingiz qayd etiladi.

2. AKKAUNT VA XAVFSIZLIK
Har bir foydalanuvchi o‘z logini va parolining maxfiyligi uchun javobgardir. Parolingizni uchinchi shaxslarga bermang. Akkauntingiz orqali qilingan harakatlar o‘zingiz tomonidan bajarilgan deb hisoblanadi.

3. IMTIHONLAR VA TESTLAR
Imtihon topshirishda halollik qoidalariga rioya qiling: boshqa manbalardan ko‘chirish, uchinchi shaxs yordamidan foydalanish va tizimni aldash taqiqlanadi. Qoidabuzarlik aniqlansa, natija bekor qilinishi va akkaunt cheklanishi mumkin.

4. MA’LUMOTLAR
Platformada saqlanadigan o‘quv natijalari, belgilar va shaxsiy ma’lumotlar maktab doirasida aylanadi va uchinchi shaxslarga berilmaydi. Eski imtihon materiallari belgilangan muddatdan so‘ng ogohlantirish bilan o‘chirilishi mumkin — muhimlarini oldindan yuklab oling.

5. YAKUNIY QOIDALAR
Platforma ma’muriyati ushbu shartlarga o‘zgartirish kiritish huquqiga ega. O‘zgartirishlar kuchga kirgach, platformadan foydalanishni davom ettirish yangi shartlarga rozilik bildiradi."""

DEFAULT_PRIVACY = """1. QAYSI MA’LUMOTLAR TOPLANADI
Ro‘yxatdan o‘tishda ismingiz, loginingiz, rolingiz va maktabingiz qayd etiladi. Imtihon topshirish jarayonida javoblaringiz, ballaringiz, qurilma va sessiya ma’lumotlari (IP-manzil, brauzer) platformada saqlanadi.

2. MA’LUMOTLARDAN FOYDALANISH
Ma’lumotlaringiz faqat ta’lim jarayonini tashkil etish uchun ishlatiladi: imtihonlar, natijalar dinamikasi, hisobotlar va maktablararo bellashuvlar. Ular reklama maqsadida uchinchi shaxslarga sotilmaydi yoki berilmaydi.

3. XAVFSIZLIK
Parollar shifrlangan (hash) ko‘rinishda saqlanadi. Serverga ulanishlar himoyalangan kanal orqali amalga oshiriladi. Har bir foydalanuvchi faqat o‘z roliga tegishli ma’lumotlarni ko‘ra oladi (maktablar bo‘yicha qat’iy izolyatsiya).

4. TELEGRAM BOT
Botga login va parolingiz bilan kirganingizda, chat identifikatoringiz akkauntingizga bog‘lanadi va rolingizga mos hisobotlar yuboriladi. /logout buyrug‘i bog‘lanishni bekor qiladi.

5. SIZNING HUQUQLARINGIZ
Ma’lumotlaringizni ko‘rish, tuzatish yoki o‘chirish bo‘yicha maktab direktoriga yoki platforma adminiga murojaat qilishingiz mumkin."""


class PlatformText(models.Model):
    """Singleton (pk=1): superadmin-managed texts shown to every user."""

    announcement_title = models.CharField(max_length=160, default='📢 Muhim e’lon', verbose_name='E’lon sarlavhasi')
    announcement_body = models.TextField(blank=True, default='', verbose_name='E’lon matni')
    terms_body = models.TextField(default=DEFAULT_TERMS, verbose_name='Platforma shartlari')
    privacy_body = models.TextField(default=DEFAULT_PRIVACY, verbose_name='Maxfiylik siyosati')
    announcement_version = models.PositiveIntegerField(default=1)
    terms_version = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Platforma matnlari'
        verbose_name_plural = 'Platforma matnlari'

    def __str__(self):
        return f'Platforma matnlari (e’lon v{self.announcement_version}, shartlar v{self.terms_version})'

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class TextAcknowledgement(models.Model):
    KIND_TERMS = 'terms'
    KIND_ANNOUNCEMENT = 'announcement'
    KIND_CHOICES = [
        (KIND_TERMS, 'Platforma shartlari'),
        (KIND_ANNOUNCEMENT, 'E’lon'),
    ]

    user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='text_acks')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    version = models.PositiveIntegerField()
    acknowledged_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'kind'], name='unique_user_text_ack'),
        ]
        verbose_name = 'Matn tasdig‘i'
        verbose_name_plural = 'Matn tasdiqlari'

    def __str__(self):
        return f'{self.user} · {self.kind} v{self.version}'


class Announcement(models.Model):
    """Published announcement shown to everyone (topbar bell + badge)."""

    title = models.CharField(max_length=180)
    body = models.TextField()
    created_by = models.ForeignKey(
        'accounts.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='announcements')
    is_published = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'E’lon'
        verbose_name_plural = 'E’lonlar'

    def __str__(self):
        return self.title


class AnnouncementRead(models.Model):
    announcement = models.ForeignKey(Announcement, on_delete=models.CASCADE, related_name='reads')
    user = models.ForeignKey('accounts.User', on_delete=models.CASCADE, related_name='announcement_reads')
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['announcement', 'user'], name='unique_announcement_read'),
        ]
        verbose_name = 'O‘qilgan e’lon'
        verbose_name_plural = 'O‘qilgan e’lonlar'
