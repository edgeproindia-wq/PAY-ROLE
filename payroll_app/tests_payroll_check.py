import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .payroll_check import run_checks
from .tests import make_company, make_employee, make_user


class PayrollCheckTests(TestCase):
    def setUp(self):
        self.co = make_company('Check Co')
        self.owner = make_user('chk_owner', 'COMPANY_OWNER', self.co)
        self.e = make_employee(self.co, 'C1', 'c1@r.test')
        SalaryStructure.objects.create(employee=self.e, basic=Decimal('20000'), hra=Decimal('10000'), conveyance=0, special_allowance=Decimal('10000'),
                                       effective_from=datetime.date(2026, 1, 1))
        self.run = PayrollRun.objects.create(company=self.co, month='November 2026')
        self.client.force_login(self.owner)

    def _line(self, **kw):
        base = dict(payroll_run=self.run, employee=self.e, basic=20000, hra=10000, gross_salary=40000, total_earnings=40000, total_deductions=1000,
                    pf=1000, net_pay=39000)
        base.update(kw)
        return PayrollRunLine.objects.create(**base)

    def test_good_line_passes(self):
        self._line()
        checks, _ = run_checks(self.co, self.run)
        bad = [c['title'] for c in checks if c['status'] == 'FAIL']
        self.assertEqual(bad, [])

    def test_wrong_net_and_short_deduction_are_flagged(self):
        self._line(total_deductions=50000, pf=50000, net_pay=0)
        checks, _ = run_checks(self.co, self.run)
        titles = {c['title'] for c in checks if c['status'] == 'FAIL'}
        self.assertIn('No employee has deductions larger than pay', titles)

    def test_page_opens_for_owner_and_not_for_employee(self):
        self._line()
        self.assertContains(self.client.get(reverse('payroll_check')), 'Payroll Integration Check')
        self.client.force_login(make_user('chk_emp', 'EMPLOYEE', self.co))
        self.assertNotEqual(self.client.get(reverse('payroll_check')).status_code, 200)
