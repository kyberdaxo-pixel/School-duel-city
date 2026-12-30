"""Stage 7 tests: points, top users, profiles, awards, rating emojis."""
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Award, RatingEmojiSettings, User, UserAward
from apps.accounts.services import award_points, strongest_subject, user_rank
from apps.schools.models import School


class PointsTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='Test School')
        self.u1 = User.objects.create_user(username='ali', first_name='Ali', role='student', school=self.school)
        self.u2 = User.objects.create_user(username='vali', first_name='Vali', role='student', school=self.school)
        self.u3 = User.objects.create_user(username='teacher1', first_name='Oqila', role='teacher', school=self.school)

    def test_award_points_and_rank(self):
        award_points(self.u1, 25, 'exam')
        award_points(self.u2, 10, 'exam')
        award_points(self.u3, 50, 'teacher_test')
        self.u1.refresh_from_db()
        self.assertEqual(self.u1.points, 25)
        self.assertEqual(user_rank(self.u1), 2)
        self.assertEqual(user_rank(self.u3), 1)

    def test_rank_scoped_by_role(self):
        award_points(self.u1, 30, 'exam')
        award_points(self.u2, 10, 'exam')
        award_points(self.u3, 99, 'teacher_test')
        self.assertEqual(user_rank(self.u1, role='student'), 1)
        self.assertEqual(user_rank(self.u3, role='teacher'), 1)

    def test_top_users_page_and_search(self):
        award_points(self.u1, 25, 'exam')
        award_points(self.u2, 10, 'exam')
        self.client.force_login(self.u1)
        response = self.client.get(reverse('top_users'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Ali', content)
        self.assertIn('25', content)
        response = self.client.get(reverse('top_users') + '?q=Vali')
        self.assertIn('Vali', response.content.decode())
        self.assertEqual(response.context['users'][0].username, 'vali')

    def test_rating_emoji_editable_by_admin(self):
        from apps.billing.features import grant_tariff
        grant_tariff(self.school, 'unlimited')
        st = RatingEmojiSettings.get_solo()
        st.first = '🔥'
        st.save()
        award_points(self.u1, 100, 'exam')
        award_points(self.u2, 5, 'exam')
        self.client.force_login(self.u1)
        content = self.client.get(reverse('top_users')).content.decode()
        self.assertIn('🔥', content)

    def test_public_profile(self):
        award_points(self.u1, 42, 'exam')
        self.client.force_login(self.u2)
        response = self.client.get(reverse('public_profile', args=[self.u1.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('42', response.content.decode())

    def test_award_assign_and_detail(self):
        admin = User.objects.create_superuser(username='boss', first_name='Boss')
        medal = Award.objects.create(name='Hafta chempioni', emoji='🏅', points=20)
        self.client.force_login(admin)
        response = self.client.post(reverse('admin_awards'), {
            'action': 'assign', 'user_id': self.u1.pk, 'award_id': medal.pk, 'note': 'yaxshi',
        })
        self.assertRedirects(response, reverse('admin_awards'))
        self.u1.refresh_from_db()
        self.assertEqual(self.u1.points, 20)
        self.assertTrue(UserAward.objects.filter(user=self.u1, award=medal).exists())
        self.client.force_login(self.u2)
        detail = self.client.get(reverse('award_detail', args=[medal.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertIn('Ali', detail.content.decode())

    def test_strongest_subject_none_when_no_answers(self):
        self.assertIsNone(strongest_subject(self.u1))


class AnnouncementTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name='S2')
        self.admin = User.objects.create_superuser(username='root2', first_name='Root')
        self.student = User.objects.create_user(username='stud', first_name='Stud', role='student', school=self.school)

    def test_badge_and_read_flow(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('announcements'), {'title': 'Yangi', 'body': 'Matn'})
        self.assertRedirects(response, reverse('announcements'))
        self.client.force_login(self.student)
        home = self.client.get(reverse('dashboard'))
        self.assertEqual(home.context['unread_announcements'], 1)
        page = self.client.get(reverse('announcements'))
        self.assertIn('Yangi', page.content.decode())
        home2 = self.client.get(reverse('dashboard'))
        self.assertEqual(home2.context['unread_announcements'], 0)

    def test_only_superadmin_publishes(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse('announcements'), {'title': 'Hack', 'body': 'x'})
        self.assertEqual(response.status_code, 200)
        from apps.core.models import Announcement
        self.assertFalse(Announcement.objects.filter(title='Hack').exists())
