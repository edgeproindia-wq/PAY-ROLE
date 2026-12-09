from django.test import TestCase
from django.urls import reverse

from .models import Company, Notification, User

PWD = 'StrongPass123'


def payload(**over):
    data = {'company_name': 'NewCo Industries', 'owner_full_name': 'New Owner', 'contact_email': 'owner@newco.com',
            'contact_phone': '9876543210', 'address': 'Hosur', 'username': 'newowner', 'password1': PWD, 'password2': PWD}
    data.update(over)
    return data


class NewCompanyNeedsAdminApprovalByDefault(TestCase):
    """No settings override here: this is exactly what a fresh deploy does."""

    def test_register_then_cannot_sign_in_until_the_admin_approves(self):
        resp = self.client.post(reverse('company_register'), payload(), follow=True)
        self.assertContains(resp, 'pending admin approval')
        owner = User.objects.get(username='newowner')
        self.assertFalse(owner.is_active)
        self.assertEqual(owner.company.status, 'PENDING_APPROVAL')
        resp = self.client.post(reverse('login'), {'username': 'newowner', 'password': PWD})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'pending admin approval')

    def test_the_admin_is_told_and_approval_lets_the_owner_in(self):
        admin = User.objects.create_superuser('boss', 'boss@ex.com', PWD)
        self.client.post(reverse('company_register'), payload())
        self.assertTrue(Notification.objects.filter(recipient=admin).exists())
        owner = User.objects.get(username='newowner')
        self.client.force_login(admin)
        page = self.client.get(reverse('admin_company_approvals'))
        self.assertContains(page, 'NewCo Industries')
        self.client.post(reverse('admin_company_decide', args=[owner.company.pk]), {'decision': 'APPROVED'})
        owner.refresh_from_db()
        self.assertTrue(owner.is_active)
        self.assertEqual(Company.objects.get(pk=owner.company.pk).status, 'APPROVED')

    def test_a_rejected_company_stays_locked_out(self):
        admin = User.objects.create_superuser('boss2', 'boss2@ex.com', PWD)
        self.client.post(reverse('company_register'), payload())
        owner = User.objects.get(username='newowner')
        self.client.force_login(admin)
        self.client.post(reverse('admin_company_decide', args=[owner.company.pk]), {'decision': 'REJECTED', 'reason': 'Test'})
        self.client.logout()
        resp = self.client.post(reverse('login'), {'username': 'newowner', 'password': PWD})
        self.assertEqual(resp.status_code, 200)
        owner.refresh_from_db()
        self.assertFalse(owner.is_active)