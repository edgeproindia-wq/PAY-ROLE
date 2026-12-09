from django.core import mail
from django.test import TestCase
from django.urls import reverse

from .models import User

PWD = 'StrongPass123'


def payload(**over):
    data = {'company_name': 'KeepPw Industries', 'owner_full_name': 'Keep Owner', 'contact_email': 'keep@kp.com',
            'contact_phone': '9876543210', 'address': 'Hosur', 'username': 'keepowner', 'password1': PWD, 'password2': PWD}
    data.update(over)
    return data


class OwnerKeepsTheirOwnPasswordTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('boss', 'boss@ex.com', 'AdminPass#123')
        self.client.post(reverse('company_register'), payload())
        self.owner = User.objects.get(username='keepowner')

    def approve(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('admin_company_decide', args=[self.owner.company.pk]), {'decision': 'APPROVED'}, follow=True)
        self.client.logout()
        return r

    def test_after_approval_the_owner_signs_in_with_the_password_they_chose(self):
        self.approve()
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active)
        self.assertTrue(self.owner.check_password(PWD))
        self.assertFalse(self.owner.must_change_password)
        resp = self.client.post(reverse('login'), {'username': 'keepowner', 'password': PWD})
        self.assertRedirects(resp, reverse('post_login_redirect'), fetch_redirect_response=False)

    def test_company_id_also_works_as_login(self):
        self.approve()
        self.owner.company.refresh_from_db()
        self.assertTrue(self.client.login(username=self.owner.company.company_code, password=PWD))

    def test_admin_screen_and_email_never_show_a_password(self):
        r = self.approve()
        self.assertContains(r, 'chose at registration')
        self.assertTrue(all(PWD not in m.body for m in mail.outbox))
        self.assertTrue(any('same password you chose' in m.body for m in mail.outbox))