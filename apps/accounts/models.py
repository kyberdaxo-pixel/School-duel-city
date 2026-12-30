import base64
import hashlib
import hmac
import struct
import time
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPERADMIN = 'superadmin', 'Superadmin'
        SCHOOL_ADMIN = 'school_admin', 'School admin / Direktor'
        TEACHER = 'teacher', 'Ustoz'
        STUDENT = 'student', 'O‘quvchi'
        PARENT = 'parent', 'Ota-ona'
        MODERATOR = 'moderator', 'Moderator'
        FINANCE_ADMIN = 'finance_admin', 'Moliya admini'
        SUPPORT_AGENT = 'support_agent', 'Yordam xizmati'

    school = models.ForeignKey('schools.School', on_delete=models.SET_NULL, null=True, blank=True, related_name='members')
    role = models.CharField(max_length=30, choices=Role.choices, default=Role.STUDENT)
    phone = models.CharField(max_length=40, blank=True)
    telegram_username = models.CharField(max_length=80, blank=True)
    telegram_chat_id = models.CharField(max_length=32, blank=True, help_text='Telegram bot shu chat_id ga shaxsiy hisobot yuboradi')
    language = models.CharField(max_length=10, default='uz_lat')
    timezone = models.CharField(max_length=80, default='Asia/Tashkent')
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)
    must_change_password = models.BooleanField(default=False)
    token_version = models.PositiveIntegerField(default=1)
    elo = models.PositiveIntegerField(default=1200)
    points = models.PositiveIntegerField(default=0, verbose_name='Platforma ballari')
    last_seen_at = models.DateTimeField(null=True, blank=True, verbose_name='Oxirgi faollik')
    league = models.CharField(max_length=60, blank=True)
    two_factor_enabled = models.BooleanField(default=False)
    two_factor_secret = models.CharField(max_length=64, blank=True)
    last_login_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['first_name', 'last_name', 'username']

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    def generate_two_factor_secret(self):
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
        # A random, base32-looking secret; no external package is required.
        import secrets
        self.two_factor_secret = ''.join(secrets.choice(alphabet) for _ in range(32))
        return self.two_factor_secret

    def totp_code(self, at_time=None):
        if not self.two_factor_secret:
            return ''
        at_time = int(at_time or time.time())
        counter = at_time // 30
        key = base64.b32decode(self.two_factor_secret + '=' * ((8 - len(self.two_factor_secret) % 8) % 8))
        msg = struct.pack('>Q', counter)
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        number = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7fffffff) % 1000000
        return f'{number:06d}'

    def verify_totp(self, code):
        if not self.two_factor_enabled or not code:
            return False
        now = int(time.time())
        return any(hmac.compare_digest(self.totp_code(now + offset * 30), code) for offset in (-1, 0, 1))


class LoginSession(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='login_sessions')
    session_key = models.CharField(max_length=40, unique=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-last_seen']

    def __str__(self):
        return f'{self.user} · {self.ip_address or "unknown"}'


class InvitationCode(models.Model):
    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='invitations')
    code = models.CharField(max_length=40, unique=True)
    role = models.CharField(max_length=30, choices=User.Role.choices, default=User.Role.STUDENT)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    expires_at = models.DateTimeField()
    used_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='used_invitations')
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.code


class PasswordResetToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reset_tokens')
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ProfileChangeRequest(models.Model):
    """A user request to change class and/or subjects.

    The request is sent to both the platform superadmin and the school
    director.  As soon as *either* of them approves it, the change is
    applied immediately (see apps.accounts.services.apply_change_request).
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Tasdiq kutilmoqda'
        APPROVED = 'approved', 'Tasdiqlandi'
        REJECTED = 'rejected', 'Rad etildi'

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='change_requests')
    school = models.ForeignKey('schools.School', on_delete=models.CASCADE, related_name='change_requests')
    change_class = models.BooleanField(default=False)
    change_subjects = models.BooleanField(default=False)
    requested_class = models.ForeignKey(
        'schools.ClassGroup', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='change_requests',
    )
    requested_subjects = models.ManyToManyField('schools.Subject', blank=True, related_name='change_requests')
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_change_requests')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} · {self.get_status_display()}'

    @property
    def is_pending(self):
        return self.status == self.Status.PENDING

    def can_be_reviewed_by(self, actor):
        """Superadmin or the director (school_admin) of the same school."""
        if not actor or not actor.is_authenticated:
            return False
        if actor.is_superuser:
            return True
        return actor.role == 'school_admin' and actor.school_id == self.school_id


class PointsEvent(models.Model):
    """Ledger of platform points (exam/duel/test answers, awards)."""

    REASON_EXAM = 'exam'
    REASON_DUEL = 'duel'
    REASON_DUEL_WIN = 'duel_win'
    REASON_TEACHER_TEST = 'teacher_test'
    REASON_AWARD = 'award'
    REASON_MANUAL = 'manual'
    REASON_CHOICES = [
        (REASON_EXAM, 'Imtihon javoblari'),
        (REASON_DUEL, 'Duel javoblari'),
        (REASON_DUEL_WIN, 'Duel g‘alabasi'),
        (REASON_TEACHER_TEST, 'Ustoz testi'),
        (REASON_AWARD, 'Mukofot'),
        (REASON_MANUAL, 'Qo‘lda'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='points_events')
    delta = models.IntegerField()
    reason = models.CharField(max_length=20, choices=REASON_CHOICES, default=REASON_MANUAL)
    reference = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Ball harakati'
        verbose_name_plural = 'Ball harakatlari'

    def __str__(self):
        return f'{self.user} {self.delta:+d} ({self.reason})'


class Award(models.Model):
    """Badge catalogue (superadmin-managed)."""

    name = models.CharField(max_length=120)
    emoji = models.CharField(max_length=16, default='🏆')
    description = models.CharField(max_length=255, blank=True)
    points = models.PositiveIntegerField(default=0, help_text='Berilganda qo‘shiladigan ball')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Mukofot belgisi'
        verbose_name_plural = 'Mukofot belgilari'

    def __str__(self):
        return f'{self.emoji} {self.name}'


class UserAward(models.Model):
    award = models.ForeignKey(Award, on_delete=models.CASCADE, related_name='recipients')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='awards')
    awarded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='awards_given')
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['award', 'user'], name='unique_user_award'),
        ]
        verbose_name = 'Berilgan mukofot'
        verbose_name_plural = 'Berilgan mukofotlar'

    def __str__(self):
        return f'{self.award.emoji} {self.user} · {self.award.name}'


class RatingEmojiSettings(models.Model):
    """Singleton: emojis shown next to top-rated users (superadmin-editable)."""

    first = models.CharField(max_length=16, default='👑')
    second = models.CharField(max_length=16, default='🥇')
    third = models.CharField(max_length=16, default='🥈')
    top_ten = models.CharField(max_length=16, default='⭐')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Reyting emojilari'
        verbose_name_plural = 'Reyting emojilari'

    def __str__(self):
        return f'{self.first} {self.second} {self.third} {self.top_ten}'

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    def emoji_for_rank(self, rank):
        if rank == 1:
            return self.first
        if rank == 2:
            return self.second
        if rank == 3:
            return self.third
        if rank and rank <= 10:
            return self.top_ten
        return ''
