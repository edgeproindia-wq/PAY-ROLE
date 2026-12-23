import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .salary_mgmt import seed_defaults
from .salary_mgmt_models import SalaryTemplate
from .tests import make_company, make_employee, make_user


class TemplateRunTests(TestCase):
    def setUp(self):
        self.co = make_company('TR Co')
        self.other = make_company('TR Other')
        self.owner = make_user('tr_owner', 'COMPANY_OWNER', self.co)
        seed_defaults(self.co)
        self.t = SalaryTemplate.objects.filter(company=self.co).first()
        self.e1 = make_employee(self.co, 'T1', 't1@r.test')
        self.e2 = make_employee(self.co, 'T2', 't2@r.test')
        self.f = make_employee(self.other, 'TF', 'tf@r.test')
        for e in (self.e1, self.e2):
            SalaryStructure.objects.create(employee=e, basic=Decimal('20000'), hra=Decimal('10000'), conveyance=0, special_allowance=Decimal('10000'),
                                           effective_from=datetime.date(2026, 1, 1))
        self.client.force_login(self.owner)
        self.url = reverse('sm_template_run', args=[self.t.pk])

    def test_page_lists_only_own_company(self):
        r = self.client.get(self.url, {'month': '2026-11'})
        self.assertContains(r, '<td>T1</td>')
        self.assertNotContains(r, '<td>TF</td>')
        self.assertContains(r, 'November 2026')

    def test_runs_only_ticked_employees(self):
        r = self.client.post(self.url, {'month': 'November 2026', 'emp': [self.e1.pk]})
        run = PayrollRun.objects.get(company=self.co, month='November 2026')
        self.assertRedirects(r, reverse('payroll_run_detail', args=[run.pk]))
        self.assertEqual(set(run.lines.values_list('employee__employee_code', flat=True)), {'T1'})
        self.client.post(self.url, {'month': 'November 2026', 'emp': [self.e2.pk]})        # adds T2, keeps T1
        self.assertEqual(set(run.lines.values_list('employee__employee_code', flat=True)), {'T1', 'T2'})
        self.assertEqual(PayrollRun.objects.filter(company=self.co).count(), 1)

    def test_nothing_ticked_and_other_company_employee_ignored(self):
        self.client.post(self.url, {'month': 'November 2026'})
        self.assertFalse(PayrollRun.objects.filter(company=self.co).exists())
        self.client.post(self.url, {'month': 'November 2026', 'emp': [self.f.pk]})
        self.assertFalse(PayrollRun.objects.filter(company=self.co).exists())

    def test_released_run_is_not_changed(self):
        run = PayrollRun.objects.create(company=self.co, month='November 2026', status='RELEASED')
        self.client.post(self.url, {'month': 'November 2026', 'emp': [self.e1.pk]})
        self.assertEqual(run.lines.count(), 0)

    def test_other_company_template_and_employee_role_blocked(self):
        t2 = SalaryTemplate.objects.create(company=self.other, name='X')
        self.assertEqual(self.client.get(reverse('sm_template_run', args=[t2.pk])).status_code, 404)
        self.client.force_login(make_user('tr_emp', 'EMPLOYEE', self.co))
        self.assertNotEqual(self.client.get(self.url).status_code, 200)

    def test_select_all_counts_only_employees_with_a_structure(self):
        make_employee(self.co, 'T3', 't3@r.test')                       # no salary structure
        r = self.client.get(self.url, {'month': '2026-11'})
        self.assertContains(r, 'Select all (2)')
        self.assertContains(r, 'disabled title="No salary structure"')
