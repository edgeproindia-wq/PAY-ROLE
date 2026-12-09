from django.test import TestCase
from django.urls import reverse

from .models import Company, User

PWD = 'StrongPass123'


class LoginCheckTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='Checkco', contact_email='c@ex.com', status='APPROVED', company_code='CMP0099')
        self.owner = User.objects.create_user('chkowner', 'chk@ex.com', PWD, role='COMPANY_OWNER', company=self.co)
        self.admin = User.objects.create_superuser('boss', 'boss@ex.com', 'AdminPass#123')
        self.url = reverse('admin_login_check', args=[self.co.pk])

    def test_admin_sees_account_status_and_ids(self):
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, 'Account is ready to sign in')
        self.assertContains(r, 'CMP0099')
        self.assertContains(r, 'chkowner')

    def test_password_test_match_mismatch_and_trailing_space(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.post(self.url, {'password': PWD}), 'MATCHES')
        self.assertContains(self.client.post(self.url, {'password': 'wrong'}), 'does NOT match')
        self.assertContains(self.client.post(self.url, {'password': PWD + ' '}), 'removing spaces')

    def test_problems_are_named(self):
        User.objects.filter(pk=self.owner.pk).update(is_active=False, email_verified=False)
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, 'Account is inactive')
        self.assertContains(r, 'Email not verified')

    def test_two_owners_make_the_company_id_ambiguous(self):
        User.objects.create_user('second', 'second@ex.com', PWD, role='COMPANY_OWNER', company=self.co)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url), 'More than one account')

    def test_only_the_platform_admin_can_open_it(self):
        self.client.force_login(self.owner)
        self.assertIn(self.client.get(self.url).status_code, (302, 403))
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)