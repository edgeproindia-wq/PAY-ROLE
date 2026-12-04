import base64

from django.test import TestCase
from django.urls import reverse

from .models import CompanySettings
from .tests_company_isolation import make_company, make_user
from .tests_company_logo import png


class SidebarLogoTests(TestCase):
    def setUp(self):
        self.a, self.b = make_company('Alpha Works Pvt Ltd'), make_company('Beta Works Pvt Ltd')
        self.ua, self.ub = make_user('alphaowner', 'COMPANY_OWNER', self.a), make_user('betaowner', 'COMPANY_OWNER', self.b)
        self.logo = base64.b64encode(png((200, 10, 10))).decode()
        cs = CompanySettings.objects.get_or_create(company=self.a)[0]
        cs.logo_data = self.logo
        cs.save()

    def test_owner_sees_only_own_logo(self):
        self.client.force_login(self.ua)
        self.assertContains(self.client.get(reverse('dashboard')), self.logo[:80])
        self.client.force_login(self.ub)
        self.assertNotContains(self.client.get(reverse('dashboard')), self.logo[:80])