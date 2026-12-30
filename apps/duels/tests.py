from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.schools.models import School
from .models import Duel, DuelEntry


class DuelFlowTests(TestCase):
    def setUp(self):
        self.first = School.objects.create(name='First school', code='DUEL-1', rating=1200)
        from apps.billing.features import grant_tariff
        grant_tariff(self.first, 'premium')
        self.second = School.objects.create(name='Second school', code='DUEL-2', rating=1200)
        self.third = School.objects.create(name='Third school', code='DUEL-3', rating=1200)
        grant_tariff(self.second, 'premium')
        grant_tariff(self.third, 'premium')
        self.admin = User.objects.create_user(
            username='duel_root', password='Test12345!', role='superadmin', is_superuser=True, is_staff=True,
        )
        self.duel = Duel.objects.create(
            name='City final', challenger_school=self.first, opponent_school=self.second,
            starts_at=timezone.now() - timedelta(hours=1), ends_at=timezone.now() + timedelta(hours=1),
        )
        self.first_entry = DuelEntry.objects.create(duel=self.duel, school=self.first, elo_before=1200, elo_after=1200)
        self.second_entry = DuelEntry.objects.create(duel=self.duel, school=self.second, elo_before=1200, elo_after=1200)
        self.client.force_login(self.admin)

    def result_data(self, first_score='90', second_score='80'):
        return {
            f'score_{self.first_entry.id}': first_score,
            f'score_{self.second_entry.id}': second_score,
            f'attendance_{self.first_entry.id}': '100',
            f'attendance_{self.second_entry.id}': '90',
        }

    def test_result_is_recorded_once_and_penalty_is_visible(self):
        response = self.client.post(f'/duels/{self.duel.id}/result/', self.result_data())
        self.assertEqual(response.status_code, 302)
        self.duel.refresh_from_db()
        self.first_entry.refresh_from_db()
        self.second_entry.refresh_from_db()
        self.assertEqual(self.duel.status, Duel.Status.COMPLETED)
        self.assertEqual(str(self.first_entry.adjusted_score), '90.00')
        self.assertEqual(str(self.second_entry.adjusted_score), '79.75')
        self.assertTrue(self.second_entry.penalty_applied)
        ratings = (self.first.rating, self.second.rating)
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        ratings = (self.first.rating, self.second.rating)

        # A repeated POST must not change ELO or create another result event.
        self.client.post(f'/duels/{self.duel.id}/result/', self.result_data('100', '0'))
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.rating, self.second.rating), ratings)

    def test_school_admin_cannot_open_unrelated_duel(self):
        director = User.objects.create_user(
            username='other_director', password='Test12345!', role='school_admin', school=self.third,
        )
        self.client.force_login(director)
        response = self.client.get(f'/duels/{self.duel.id}/')
        self.assertEqual(response.status_code, 403)
