from django.core.management.base import BaseCommand

from apps.telegram_bot import services


class Command(BaseCommand):
    help = 'Telegram orqali hisobotlarni yuborish (admin skaneri, direktorlar, ustozlar, o‘quvchilar)'

    def add_arguments(self, parser):
        parser.add_argument('--admin-only', action='store_true', help='Faqat platforma skanerini yuborish')

    def handle(self, *args, **options):
        if options['admin_only']:
            ok = services.send_admin_scan()
            self.stdout.write(self.style.SUCCESS('Admin skaneri yuborildi.') if ok else 'Admin chat topilmadi yoki bot o‘chiq.')
            return
        summary = services.send_all_reports()
        self.stdout.write(self.style.SUCCESS(f'Telegram hisobotlar: {summary}'))
