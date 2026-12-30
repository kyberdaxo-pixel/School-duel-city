from django.conf import settings
from django.core.management.base import BaseCommand

from apps.telegram_bot import client


class Command(BaseCommand):
    help = 'Telegram webhookni Vercel (yoki boshqa serverless) manzilga ulash'

    def add_arguments(self, parser):
        parser.add_argument('--url', default='', help='Masalan: https://schoolsduelcity.vercel.app/telegram/webhook/')

    def handle(self, *args, **options):
        url = options['url'] or getattr(settings, 'TELEGRAM_WEBHOOK_URL', '')
        if not url:
            self.stderr.write('--url bering yoki .envga TELEGRAM_WEBHOOK_URL yozing.')
            return
        if not client.bot_enabled():
            self.stderr.write('TELEGRAM_BOT_TOKEN .envda yo‘q — bot o‘chiq.')
            return
        ok = client.set_webhook(url, getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', ''))
        self.stdout.write(self.style.SUCCESS(f'Webhook o‘rnatildi: {url}') if ok else 'Webhook o‘rnatilmadi (token/URL xato).')
