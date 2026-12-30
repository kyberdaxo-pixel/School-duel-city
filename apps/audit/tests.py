from django.test import RequestFactory, TestCase
from apps.accounts.models import User
from apps.schools.models import School
from .models import AuditLog
from .services import append_audit, verify_chain
from apps.core.services import record_audit
from apps.duels.models import LeagueSeason


class AuditChainTests(TestCase):
    def test_chain_detects_tampering(self):
        school = School.objects.create(name='Audit school', code='AUDIT')
        user = User.objects.create_user(username='audit', password='Test12345!', school=school)
        first = append_audit(actor=user, school=school, action='test.first', description='one')
        second = append_audit(actor=user, school=school, action='test.second', description='two')
        self.assertEqual(second.previous_hash, first.hash)
        self.assertTrue(verify_chain())
        first.description = 'changed'
        first.save(update_fields=['description'])
        self.assertFalse(verify_chain())

    def test_global_object_does_not_inherit_actor_school(self):
        school = School.objects.create(name='Global audit school', code='GLOBAL-AUDIT')
        root = User.objects.create_user(
            username='global_audit_root', password='Test12345!', school=school,
            role='superadmin', is_superuser=True, is_staff=True,
        )
        season = LeagueSeason.objects.create(
            name='Global season', start_date='2026-01-01', end_date='2026-12-31',
        )
        request = RequestFactory().post('/duels/seasons/create/')
        request.user = root
        record_audit(request, 'test.global_object', season, 'Global event')
        log = AuditLog.objects.get(action='test.global_object')
        self.assertIsNone(log.school)
        self.assertEqual(log.actor, root)
