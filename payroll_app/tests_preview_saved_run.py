import datetime
from decimal import Decimal as D

from django.urls import reverse

from .models import PayrollRun, PayrollRunLine
from .tests_attendance_control import Base


class PreviewSavedRunTests(Base):
    def test_month_with_a_run_lists_its_employees(self):
        run = PayrollRun.objects.create(company=self.c1, month='November 2026', status='APPROVED')
        PayrollRunLine.objects.create(payroll_run=run, employee=self.e1, payslip_number='PS-9', basic=D('30000'), hra=0, conveyance=0, special_allowance=0,
                                      gross_salary=D('30000'), total_earnings=D('30000'), pf=D('800'), total_deductions=D('800'), net_pay=D('29200'),
                                      days_in_month=30, lop_days=0)
        resp = self.client.get(reverse('payroll_preview'), {'month': 'November 2026'})
        self.assertEqual(len(resp.context['saved_lines']), 1)
        self.assertContains(resp, 'saved payroll')
        self.assertContains(resp, '29200')
        self.assertNotContains(resp, 'Create this payroll')

    def test_month_without_a_run_has_no_saved_list(self):
        resp = self.client.get(reverse('payroll_preview'), {'month': 'December 2026'})
        self.assertNotIn('saved_lines', resp.context)
