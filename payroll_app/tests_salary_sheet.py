import io
from decimal import Decimal

from django.urls import reverse
from openpyxl import load_workbook

from . import salary_sheet as ss
from .salary_calc import compute_breakup
from .salary_mgmt import seed_defaults, template_lines
from .salary_mgmt_models import SalaryTemplate
from .tests_audit import company
from .tests_company_isolation import TwoCompanyFixture
from django.test import TestCase

D = Decimal


class NammaTemplateTests(TestCase):
    def setUp(self):
        self.c = company('Sheet Co')
        seed_defaults(self.c)

    def _split(self, name, ctc):
        t = SalaryTemplate.objects.get(company=self.c, name=name)
        b = compute_breakup(self.c, template_lines(t), D(ctc))
        self.assertTrue(b['ok'], b['errors'])
        return b, {e['code']: e['amount'] for e in b['earnings']}

    def test_created_once_and_never_overwritten(self):
        self.assertEqual(ss.ensure_templates(self.c), 2)
        self.assertEqual(ss.ensure_templates(self.c), 0)
        t = SalaryTemplate.objects.get(company=self.c, name=ss.HIGH_NAME)
        t.description = 'mine'
        t.save()
        ss.ensure_templates(self.c)
        self.assertEqual(SalaryTemplate.objects.get(pk=t.pk).description, 'mine')

    def test_high_template_gives_50_25_25_of_gross(self):
        ss.ensure_templates(self.c)
        b, by = self._split(ss.HIGH_NAME, '63000')          # gross 60,000 + employer PF 3,000
        self.assertEqual((b['gross'], by['BASIC'], by['HRA'], by['SPECIAL']), (D('60000.00'), D('30000.00'), D('15000.00'), D('15000.00')))

    def test_low_template_gives_50_25_25_of_gross(self):
        ss.ensure_templates(self.c)
        b, by = self._split(ss.LOW_NAME, '31800')           # gross 30,000 + employer PF 12% of 15,000
        self.assertEqual((b['gross'], by['BASIC'], by['HRA'], by['SPECIAL']), (D('30000.00'), D('15000.00'), D('7500.00'), D('7500.00')))


class SalarySheetTests(TwoCompanyFixture):
    def test_templates_page_creates_them_for_the_owner_company_only(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('sm_templates'))
        self.assertContains(r, ss.HIGH_NAME)
        self.assertFalse(SalaryTemplate.objects.filter(company=self.B, name=ss.HIGH_NAME).exists())

    def test_owner_downloads_the_sheet_with_the_namma_columns(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_salary_sheet', args=[self.runA.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Salary_', r['Content-Disposition'])
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[2]][:8], ss.HEAD[:8])
        self.assertEqual(ws.cell(2, 24).value, 'Total CTC')
        self.assertNotIn('Basic', [c.value for c in ws[2]])
        self.assertEqual(ws.cell(3, 1).value, self.a1.employee_code)
        self.assertEqual(ws.cell(3, 11).value, '=H3-J3')
        self.assertEqual(ws['X1'].value, '=SUM(X3:X3)')

    def test_run_page_has_the_button(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_detail', args=[self.runA.pk]))
        self.assertContains(r, reverse('payroll_run_download_salary_sheet', args=[self.runA.pk]))

    def test_other_company_and_employee_are_blocked(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_salary_sheet', args=[self.runB.pk]))
        self.assertIn(r.status_code, (403, 404))
        self.client.force_login(self.a1.user)
        r = self.client.get(reverse('payroll_run_download_salary_sheet', args=[self.runA.pk]))
        self.assertIn(r.status_code, (302, 403, 404))
