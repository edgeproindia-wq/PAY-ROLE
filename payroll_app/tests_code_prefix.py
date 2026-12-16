from django.test import TestCase
from django.urls import reverse

from .tests_audit import company, user, employee


class CodePrefixTests(TestCase):
    def page(self, comp, name):
        u = user(name, 'COMPANY_OWNER', comp)
        self.client.force_login(u)
        return self.client.get(reverse('employee_master')).content.decode()

    def test_single_word_company_uses_its_name(self):
        b = self.page(company('NKP'), 'nkpowner')
        self.assertIn('name="code_prefix" value="NKP"', b)

    def test_long_name_uses_initials(self):
        b = self.page(company('Namma Kanakkupillai Pvt Ltd'), 'nkowner')
        self.assertIn('name="code_prefix" value="NK"', b)

    def test_existing_employees_keep_their_prefix(self):
        c = company('Edge Axis')
        employee(c, 'EPRO0005', 'e5@ex.com')
        b = self.page(c, 'eowner')
        self.assertIn('name="code_prefix" value="EPRO"', b)

    def test_each_company_is_separate(self):
        a, c = company('NKP'), company('Other')
        employee(c, 'ZZ0001', 'z@ex.com')
        self.assertIn('value="NKP"', self.page(a, 'o1'))
        self.client.logout()
        self.assertIn('value="ZZ"', self.page(c, 'o2'))
