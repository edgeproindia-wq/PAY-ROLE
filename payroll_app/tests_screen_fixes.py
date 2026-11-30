"""Regression tests for the fixes found while testing the app by hand (Nov 2026):
the Compliance Reports PF total, the on-screen payslip lines, the Income Tax page labels and the Preview link."""
import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .payroll_engine import pf_wage_for_month
from .tests import make_company, make_employee, make_user


class ScreenFixesTests(TestCase):
    def setUp(self):
        self.co = make_company('Screen Fix Co')
        self.owner = make_user('sf_owner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'SF01', 'sf1@ex.com')
        SalaryStructure.objects.create(employee=self.emp, basic=60000, hra=30000, conveyance=6000, special_allowance=24000)
        self.client.force_login(self.owner)

    def test_compliance_reports_caps_pf_at_the_wage_ceiling(self):
        today = timezone.localdate()
        first = today.replace(day=1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        expected = (pf_wage_for_month(60000, first, last) * D('0.12')).quantize(D('0.01'))
        self.assertLess(expected, D('7200'))                                   # not 12% of the full 60,000 basic
        page = self.client.get(reverse('compliance_reports'))
        self.assertEqual(page.context['total_pf'], expected)

    def test_on_screen_payslip_shows_pt_loan_insurance_other_and_days_before_joining(self):
        run = PayrollRun.objects.create(month='October 2026', company=self.co, status='RELEASED')
        line = PayrollRunLine.objects.create(
            payroll_run=run, employee=self.emp, basic=D('10000'), hra=D('5000'), conveyance=D('1000'), special_allowance=D('4000'),
            gross_salary=D('20000'), days_in_month=31, total_earnings=D('15000'), other_earnings=D('500'),
            pf=D('1200'), professional_tax=D('200'), loan_deduction=D('300'), insurance_deduction=D('100'), other_deductions=D('50'),
            total_deductions=D('1850'), net_pay=D('13150'))
        page = self.client.get(reverse('payslip_detail', args=[line.pk]))
        for text in ('Professional Tax', 'Loan EMI', 'Insurance', 'Other Deductions', 'Other Allowances', 'Less: Days before joining'):
            self.assertContains(page, '<td>%s</td>' % text)
        self.assertEqual(page.context['not_joined'], D('5500'))                # 20,000 + 500 - 15,000

    def test_on_screen_payslip_hides_the_extra_rows_when_they_are_zero(self):
        run = PayrollRun.objects.create(month='October 2026', company=self.co, status='RELEASED')
        line = PayrollRunLine.objects.create(
            payroll_run=run, employee=self.emp, basic=D('10000'), gross_salary=D('10000'), days_in_month=31,
            total_earnings=D('10000'), pf=D('1200'), total_deductions=D('1200'), net_pay=D('8800'))
        page = self.client.get(reverse('payslip_detail', args=[line.pk]))
        for text in ('Professional Tax', 'Loan EMI', 'Less: Days before joining', 'Other Allowances'):
            self.assertNotContains(page, '<td>%s</td>' % text)

    def test_income_tax_page_describes_the_new_regime(self):
        page = self.client.get(reverse('income_tax'))
        self.assertContains(page, 'new tax regime')
        self.assertNotContains(page, 'old regime')
        self.assertContains(page, '4,00,000')

    def test_preview_link_carries_the_chosen_month(self):
        page = self.client.get(reverse('payroll_combined'))
        self.assertContains(page, 'data-base="%s"' % reverse('payroll_preview'))
        self.assertContains(page, "encodeURIComponent(m.value)")
