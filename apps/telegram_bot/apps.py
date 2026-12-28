import os
import sys

from django.apps import AppConfig


class TelegramBotConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.telegram_bot'
    label = 'telegram_bot'
    verbose_name = 'Telegram bot'

    def ready(self):
        """When the developer runs Django locally, the bot runs with it.

        ``python manage.py runserver`` spawns the bot polling/scheduler
        threads automatically (only in the serving process, ``RUN_MAIN``),
        so no separate terminal is needed.  The bot stays off completely
        when no token is configured in .env.
        """
        if 'runserver' not in sys.argv:
            return
        if os.environ.get('RUN_MAIN') != 'true':
            return
        from django.conf import settings
        if not (getattr(settings, 'TELEGRAM_ENABLED', False) and getattr(settings, 'TELEGRAM_BOT_TOKEN', '')):
            return
        if getattr(settings, 'TELEGRAM_WEBHOOK_URL', ''):
            # Production webhook is set: polling would conflict (409).
            return
        from apps.telegram_bot.services import start_bot_threads
        start_bot_threads()
