"""Persistent bot state: superadmin-configurable scan settings and the
multi-step Telegram login flow (username -> password) used by the webhook.
"""
from datetime import timedelta

from django.db import models
from django.utils import timezone

ALLOWED_INTERVALS = (30, 60, 180, 360, 720, 1440)


def interval_label(minutes):
    if minutes < 60:
        return f'{minutes} daqiqa'
    hours = minutes // 60
    return f'har {hours} soat' if hours > 1 else 'har 1 soat'


class TelegramBotSettings(models.Model):
    """Singleton (pk=1) bot settings, editable from Telegram by a superadmin."""

    enabled = models.BooleanField(default=True, verbose_name='Avto-hisobot yoqilgan')
    interval_minutes = models.PositiveIntegerField(default=60, verbose_name='Interval (daqiqa)')
    last_scan_at = models.DateTimeField(null=True, blank=True, verbose_name='Oxirgi skaner')
    last_cleanup_at = models.DateTimeField(null=True, blank=True, verbose_name='Oxirgi oylik tozalash')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Telegram bot sozlamalari'
        verbose_name_plural = 'Telegram bot sozlamalari'

    def __str__(self):
        return f'interval={self.interval_minutes}min enabled={self.enabled}'

    @classmethod
    def get_solo(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    def scan_due(self, now=None):
        if not self.enabled:
            return False
        if self.last_scan_at is None:
            return True
        return (now or timezone.now()) - self.last_scan_at >= timedelta(minutes=self.interval_minutes)


class TelegramLoginStep(models.Model):
    """One row per chat while the user is logging in through the bot."""

    STEP_LOGIN = 'await_login'
    STEP_PASSWORD = 'await_password'

    chat_id = models.CharField(max_length=32, primary_key=True)
    username = models.CharField(max_length=150, blank=True)
    step = models.CharField(max_length=20, default=STEP_LOGIN)
    attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Telegram login qadami'
        verbose_name_plural = 'Telegram login qadamlari'

    def __str__(self):
        return f'{self.chat_id}: {self.step} ({self.username})'

    def is_fresh(self):
        return timezone.now() - self.updated_at < timedelta(minutes=10)
