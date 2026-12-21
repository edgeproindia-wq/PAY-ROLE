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
        self.assertEqual(ws.cell(2, 25).value, 'Total CTC')
        self.assertIn('Basic pay after LOP', [c.value for c in ws[2]])
        self.assertEqual(ws.cell(3, 1).value, self.a1.employee_code)
        self.assertEqual(ws.cell(3, 12).value, '=I3-K3')
        self.assertEqual(ws['Y1'].value, '=SUM(Y3:Y3)')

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

    def test_pdf_download_and_button(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_salary_pdf', args=[self.runA.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertIn('Salary_', r['Content-Disposition'])
        page = self.client.get(reverse('payroll_run_detail', args=[self.runA.pk]))
        self.assertContains(page, reverse('payroll_run_download_salary_pdf', args=[self.runA.pk]))

    def test_pdf_is_blocked_for_other_company(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_salary_pdf', args=[self.runB.pk]))
        self.assertIn(r.status_code, (403, 404))

    def test_sheet_rules_match_the_namma_file(self):
        from types import SimpleNamespace as N
        e = N(employee_code='E1', bank_name='HDFC Bank', bank_account_no='1', ifsc_code='', full_name='A B', department='Hosur')
        ln = N(employee=e, basic=D('43500'), hra=D('21750'), gross_salary=D('87000'), lop_days=D('2'), pf=D('3000'), professional_tax=D('200'),
               tds=D('0'), esi=D('0'), insurance_deduction=D('0'), other_deductions=D('0'), advance_deduction=D('0'), loan_deduction=D('0'),
               reimbursements=D('1400'), arrears=D('0'), other_earnings=D('13392'))
        v = ss.line_values(ln)
        self.assertEqual(v['lop'], D('2900'))
        self.assertEqual((v['after'], v['m'], v['n']), (D('40600'), D('20300'), D('20300')))
        self.assertEqual((v['pf_er'], v['net']), (D('3000'), D('78000')))
        self.assertEqual((v['actual'], v['ctc']), (D('92792'), D('84200')))
