from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.schools.models import School
from .models import Subscription
from .services import effective_status, price_multiplier


class BillingTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Billing school', code='BILLING')
        self.now = timezone.now()

    def subscription(self, **kwargs):
        values = {
            'school': self.school, 'plan': 'base', 'status': 'paid',
            'base_price': Decimal('100'), 'student_count': 600,
            'starts_at': self.now - timedelta(days=1), 'ends_at': self.now + timedelta(days=30),
        }
        values.update(kwargs)
        return Subscription.objects.create(**values)

    def test_requested_multiplier_bands(self):
        self.assertEqual(price_multiplier('base', 300), Decimal('1.00'))
        self.assertEqual(price_multiplier('base', 600), Decimal('1.00'))
        self.assertEqual(price_multiplier('base', 601), Decimal('1.50'))
        self.assertEqual(price_multiplier('base', 900), Decimal('1.50'))
        self.assertEqual(price_multiplier('base', 901), Decimal('2.25'))
        self.assertEqual(price_multiplier('pilot_free', 1000), Decimal('0.00'))

    def test_amount_uses_calculated_multiplier(self):
        subscription = self.subscription(student_count=901)
        self.assertEqual(subscription.multiplier, Decimal('2.25'))
        self.assertEqual(subscription.amount, Decimal('225.00'))

    def test_paid_status_moves_through_grace_to_expired(self):
        subscription = self.subscription(ends_at=self.now - timedelta(days=1))
        self.assertEqual(effective_status(subscription, now=self.now), 'grace_period')
        subscription.ends_at = self.now - timedelta(days=8)
        self.assertEqual(effective_status(subscription, now=self.now), 'expired')

    def test_school_admin_cannot_self_approve_subscription(self):
        admin = User.objects.create_user(
            username='director', password='Test12345!', role='school_admin', school=self.school,
        )
        self.client.force_login(admin)
        response = self.client.post('/billing/subscriptions/create/', {
            'school': self.school.pk, 'plan': 'base', 'status': 'paid',
            'base_price': '100', 'student_count': '601',
            'starts_at': '2026-12-01T10:00', 'ends_at': '2027-01-01T10:00',
        })
        self.assertEqual(response.status_code, 302)
        subscription = Subscription.objects.get(school=self.school)
        self.assertEqual(subscription.status, 'pending_verification')
        self.assertEqual(subscription.multiplier, Decimal('1.50'))
