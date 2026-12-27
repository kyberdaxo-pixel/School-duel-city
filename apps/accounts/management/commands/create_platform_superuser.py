import os
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User
from apps.schools.models import School, AcademicYear, ClassGroup, Subject


class Command(BaseCommand):
    help = 'Create or update the platform superuser. Password is read from DJANGO_SUPERUSER_PASSWORD (never stored in source).'

    def add_arguments(self, parser):
        parser.add_argument('--username', default=os.environ.get('DJANGO_SUPERUSER_USERNAME', 'xalilulloh'))
        parser.add_argument('--school', default='Xalilulloh Maktablari')
        parser.add_argument('--must-change-password', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        password = os.environ.get('DJANGO_SUPERUSER_PASSWORD')
        if not password:
            raise CommandError('Set DJANGO_SUPERUSER_PASSWORD in the environment; the password is not hard-coded.')
        if len(password) < 8:
            raise CommandError('Password must contain at least 8 characters.')
        school, _ = School.objects.get_or_create(code='XALILULLOH', defaults={'name': options['school'], 'official_name': options['school'], 'tariff': 'pilot_free'})
        year, _ = AcademicYear.objects.get_or_create(school=school, name='2026–2027', defaults={'start_date': '2026-09-01', 'end_date': '2027-06-30', 'is_current': True})
        class_group, _ = ClassGroup.objects.get_or_create(school=school, academic_year=year, name='9-A', defaults={'grade': 9})
        Subject.objects.get_or_create(school=school, name='Matematika', defaults={'code': 'MAT'})
        user, created = User.objects.get_or_create(username=options['username'], defaults={
            'first_name': 'Xalilulloh', 'last_name': '', 'email': '', 'role': 'superadmin',
            'school': school, 'is_staff': True, 'is_superuser': True, 'is_active': True,
            'must_change_password': options['must_change_password'],
        })
        user.role = 'superadmin'
        user.school = school
        user.is_staff = True
        user.is_superuser = True
        user.is_active = True
        user.must_change_password = options['must_change_password']
        user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS(f'Superuser {user.username} tayyor (yangi: {created}). Maktab va 9-A sinfi ham tayyor.'))
        self.stdout.write('Parol environment o‘zgaruvchidan ishlatildi va bazada xesh sifatida saqlandi.')
