import json

from django.test import TestCase
from django.urls import reverse

from .models import Company, Employee, User
from .salary_mgmt import seed_defaults
from .salary_mgmt_models import SalaryTemplate


class SalaryStructureFillTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('sfo', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.emp_user = User.objects.create_user('sfe', 'e@a.com', 'Zx#Quartz7788', role='EMPLOYEE', company=self.co)
        self.client.force_login(self.owner)
        seed_defaults(self.co)
        seed_defaults(self.other)
        self.t = SalaryTemplate.objects.filter(company=self.co).first()

    def test_page_has_template_fill_box(self):
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, 'Fill from template')

    def test_lists_only_own_templates(self):
        j = self.client.get(reverse('salary_structure_fill'), {'templates': 1}).json()
        ids = {t['id'] for t in j['templates']}
        self.assertIn(self.t.pk, ids)
        self.assertFalse(ids & set(SalaryTemplate.objects.filter(company=self.other).values_list('pk', flat=True)))

    def test_fill_gives_the_four_boxes(self):
        j = self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '30000'}).json()
        self.assertTrue(j['ok'])
        self.assertEqual(j['basic'], '12000.00')
        self.assertEqual(j['hra'], '6000.00')
        gross = sum(float(j[k]) for k in ('basic', 'hra', 'conveyance', 'special_allowance'))
        self.assertAlmostEqual(gross, float(j['gross']), places=2)      # the four boxes add up to the template's gross
        self.assertIn('pf', j['estimate'])

    def test_annual_ctc(self):
        j = self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '360000', 'per': 'annual'}).json()
        self.assertEqual(j['basic'], '12000.00')

    def test_bad_input_and_other_company_template(self):
        theirs = SalaryTemplate.objects.filter(company=self.other).first()
        url = reverse('salary_structure_fill')
        self.assertEqual(self.client.get(url, {'template': theirs.pk, 'ctc': '30000'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'template': self.t.pk, 'ctc': 'abc'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'template': self.t.pk, 'ctc': '0'}).status_code, 400)

    def test_employee_cannot_use_it(self):
        self.client.force_login(self.emp_user)
        self.assertNotEqual(self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '30000'}).status_code, 200)
