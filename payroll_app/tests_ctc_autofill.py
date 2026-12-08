from django.test import TestCase
from django.urls import reverse

from .tests_company_isolation import make_company, make_user


class CtcAutoFillTests(TestCase):
    def test_form_fills_by_itself_when_the_ctc_is_typed(self):
        co = make_company('Ctc Co')
        self.client.force_login(make_user('ctcowner', 'COMPANY_OWNER', co))
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, 'autoFillCtc')
        self.assertContains(r, "$('t_ctc').addEventListener('input',autoFillCtc)")