import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .models_features import Loan, LoanRepayment
from .tests import make_company, make_employee, make_user

D = Decimal


class DeductionCapTests(TestCase):
    def setUp(self):
        self.co = make_company('Cap Co')
        self.owner = make_user('capowner', 'COMPANY_OWNER', self.co)
        self.e = make_employee(self.co, 'EPRO001', 'cap1@example.com')
        self.rich = make_employee(self.co, 'EPRO002', 'cap2@example.com')
        SalaryStructure.objects.create(employee=self.e, basic=6000, hra=2000, conveyance=1000, special_allowance=1000)      # gross 10000
        SalaryStructure.objects.create(employee=self.rich, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        self.client.force_login(self.owner)

    def loan(self, emp, ref, kind, amount, emi):
        return Loan.objects.create(company=self.co, employee=emp, reference_no=ref, loan_type=kind, loan_amount=D(amount), tenure_months=10,
                                   emi_amount=D(emi), start_date=datetime.date(2026, 9, 1), status='ACTIVE')

    def make_run(self):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'September 2026'}, follow=True)
        return PayrollRun.objects.get(company=self.co, month='September 2026')

    def test_recovery_never_exceeds_what_is_payable_and_balance_stays_true(self):
        loan = self.loan(self.e, 'L1', 'PERSONAL', '90000', '9000')
        adv = self.loan(self.e, 'A1', 'SALARY_ADVANCE', '90000', '9000')
        line = PayrollRunLine.objects.get(payroll_run=self.make_run(), employee=self.e)
        self.assertGreaterEqual(line.net_pay, 0)
        self.assertEqual(line.total_earnings - line.total_deductions, line.net_pay)           # nothing is deducted that was not paid
        taken = LoanRepayment.objects.filter(line=line)
        self.assertEqual(sum(r.amount for r in taken), line.loan_deduction + line.advance_deduction)
        self.assertLess(line.loan_deduction + line.advance_deduction, D('18000'))
        self.assertTrue(all(r.amount <= D('9000') for r in taken))                              # never more than the approved EMI
        self.assertEqual(taken.count(), 2 if line.loan_deduction and line.advance_deduction else 1)

    def test_normal_employee_is_unchanged(self):
        self.loan(self.rich, 'L2', 'PERSONAL', '20000', '2000')
        self.loan(self.rich, 'A2', 'SALARY_ADVANCE', '10000', '3000')
        line = PayrollRunLine.objects.get(payroll_run=self.make_run(), employee=self.rich)
        self.assertEqual((line.loan_deduction, line.advance_deduction), (D('2000.00'), D('3000.00')))
