from django.core.management.base import BaseCommand

from apps.telegram_bot import client, services


class Command(BaseCommand):
    help = 'Telegram botni alohida ishga tushirish (runserver bilan birga avtomatik ham boshlanadi)'

    def handle(self, *args, **options):
        if not client.bot_enabled():
            self.stderr.write('TELEGRAM_BOT_TOKEN .env da ko‘rsatilmagan — bot o‘chiq.')
            return
        self.stdout.write('Telegram bot ishga tushdi (Ctrl+C bilan to‘xtating)...')
        services.start_bot_threads()
        try:
            import time
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            self.stdout.write('Bot to‘xtatildi.')
