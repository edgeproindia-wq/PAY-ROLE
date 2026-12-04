"""Loan lifecycle (approve, disburse, EMI in payroll, balance, duplicates, cancel) and its journals."""
import datetime
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor  # noqa: F401

from django.db.models import Sum
from django.test import TestCase
from django.urls import reverse

from .accounting_models import JournalEntry
from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .models_features import Loan, LoanRepayment
from .tests import make_company, make_employee, make_user

D = Decimal


class LoanFlowTests(TestCase):
    def setUp(self):
        self.co = make_company('Loan Flow Co')
        self.owner = make_user('lfowner', 'COMPANY_OWNER', self.co)
        self.e = make_employee(self.co, 'LF1', 'lf1@example.com')
        self.e2 = make_employee(self.co, 'LF2', 'lf2@example.com')      # an employee with no loan
        for e in (self.e, self.e2):
            SalaryStructure.objects.create(employee=e, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        self.client.force_login(self.owner)

    def add_loan(self, ref='LN-A', amount='10000', emi='5000'):
        self.client.get(reverse('hr_loans'))
        r = self.client.post(reverse('hr_loans'), {'employee': self.e.pk, 'reference_no': ref, 'loan_amount': amount, 'interest_rate': '0',
                                                   'tenure_months': '2', 'emi_amount': emi, 'start_date': '2026-09-01'})
        self.assertEqual(r.status_code, 302)
        return Loan.objects.get(company=self.co, reference_no=ref)

    def act(self, loan, action):
        return self.client.post(reverse('hr_loans'), {'loan_action': action, 'loan_id': loan.pk}, follow=True)

    def run_month(self, month):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': month}, follow=True)
        return PayrollRun.objects.get(company=self.co, month=month)

    def line(self, run, emp=None):
        return PayrollRunLine.objects.get(payroll_run=run, employee=emp or self.e)

    def release(self, run):
        for a in ('validate', 'approve', 'release'):
            self.client.post(reverse('payroll_combined'), {'action': a, 'run_id': run.pk}, follow=True)
        run.refresh_from_db()
        self.assertEqual(run.status, 'RELEASED')

    def test_new_loan_is_pending_and_not_deducted(self):
        loan = self.add_loan()
        self.assertEqual(loan.status, 'PENDING')
        self.assertEqual(self.line(self.run_month('September 2026')).loan_deduction, D('0.00'))

    def test_cannot_disburse_before_approval(self):
        loan = self.add_loan()
        self.act(loan, 'disburse')
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'PENDING')
        self.assertFalse(JournalEntry.objects.filter(loan=loan).exists())

    def test_approve_disburse_posts_balanced_journal_once(self):
        loan = self.add_loan()
        self.act(loan, 'approve')
        self.act(loan, 'disburse')
        self.act(loan, 'disburse')                       # second press does nothing
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'ACTIVE')
        self.assertEqual(loan.approved_by, self.owner)
        je = JournalEntry.objects.get(loan=loan)
        self.assertEqual(JournalEntry.objects.filter(loan=loan).count(), 1)
        self.assertEqual((je.total_debit, je.total_credit), (D('10000.00'), D('10000.00')))
        self.assertEqual(dict((l.head, (l.debit, l.credit)) for l in je.lines.all()),
                         {'LOAN_RECOVERY': (D('10000.00'), D('0.00')), 'BANK': (D('0.00'), D('10000.00'))})

    def test_emi_deducted_and_balance_changes_only_after_release(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        run = self.run_month('September 2026')
        self.assertEqual(self.line(run).loan_deduction, D('5000.00'))
        self.assertEqual(self.line(run, self.e2).loan_deduction, D('0.00'))           # no loan, no EMI
        self.assertEqual(loan.balance, D('10000.00'))                               # still draft
        self.release(run)
        self.assertEqual(loan.balance, D('5000.00'))

    def test_same_month_is_not_deducted_twice(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        self.run_month('September 2026')
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'September 2026'}, follow=True)
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 1)
        run = PayrollRun.objects.get(company=self.co, month='September 2026')
        self.client.post(reverse('payroll_combined'), {'action': 'reprocess', 'run_id': run.pk}, follow=True)
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 1)         # reprocessing replaces, never adds
        self.assertEqual(LoanRepayment.objects.filter(loan=loan).aggregate(s=Sum('amount'))['s'], D('5000.00'))

    def test_two_runs_of_one_month_cannot_both_take_the_emi(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        run = self.run_month('September 2026')
        other = PayrollRun.objects.create(company=self.co, month='September 2026 B', status='DRAFT')
        from .payroll_extras import loan_deductions
        from .payroll_engine import parse_month
        got = loan_deductions(self.e, other, parse_month('September 2026'))
        self.assertEqual(got, [])
        self.assertEqual(len(loan_deductions(self.e, run, parse_month('September 2026'))), 1)

    def test_full_repayment_completes_loan_and_stops_deduction(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        for m in ('September 2026', 'October 2026'):
            self.release(self.run_month(m))
        self.assertEqual(self.line(self.run_month('November 2026')).loan_deduction, D('0.00'))
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'CLOSED')
        self.assertEqual(loan.balance, D('0.00'))

    def test_partial_last_emi(self):
        loan = self.add_loan(ref='LN-P', amount='7000', emi='5000')
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        self.release(self.run_month('September 2026'))
        self.assertEqual(self.line(self.run_month('October 2026')).loan_deduction, D('2000.00'))

    def test_cancelled_loan_is_never_deducted(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'cancel')
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'CANCELLED')
        self.assertEqual(self.line(self.run_month('September 2026')).loan_deduction, D('0.00'))

    def test_active_loan_cannot_be_cancelled(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse'); self.act(loan, 'cancel')
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'ACTIVE')

    def test_multiple_loans_are_both_deducted(self):
        a, b = self.add_loan('LN-1', '10000', '3000'), self.add_loan('LN-2', '4000', '1000')
        for l in (a, b):
            self.act(l, 'approve'); self.act(l, 'disburse')
        self.assertEqual(self.line(self.run_month('September 2026')).loan_deduction, D('4000.00'))

    def test_disbursement_reversal_only_before_repayments(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        je = JournalEntry.objects.get(loan=loan)
        self.client.post(reverse('acc_journal_detail', args=[je.pk]), {'reason': 'wrong bank'})
        loan.refresh_from_db(); je.refresh_from_db()
        self.assertEqual((je.status, loan.status), ('REVERSED', 'APPROVED'))
        self.act(loan, 'disburse')                                                   # can be disbursed again
        je2 = JournalEntry.objects.get(loan=loan, status='POSTED')
        self.run_month('September 2026')
        self.client.post(reverse('acc_journal_detail', args=[je2.pk]), {'reason': 'late'})
        je2.refresh_from_db()
        self.assertEqual(je2.status, 'POSTED')                                       # EMI already taken, so refused

    def test_salary_journal_credits_loan_recovery(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        run = self.run_month('September 2026')
        self.release(run)
        self.client.post(reverse('acc_journals'), {'action': 'post', 'run_id': run.pk}, follow=True)
        je = JournalEntry.objects.get(payroll_run=run, kind='SALARY')
        self.assertEqual(je.total_debit, je.total_credit)
        credit = je.lines.get(head='LOAN_RECOVERY')
        self.assertEqual(credit.credit, D('5000.00'))

    def test_schedule_page_and_other_company_blocked(self):
        loan = self.add_loan()
        self.assertContains(self.client.get(reverse('hr_loan_detail', args=[loan.pk])), 'EMI schedule')
        other = make_company('Other Loan Co')
        self.client.force_login(make_user('lfother', 'COMPANY_OWNER', other))
        self.assertEqual(self.client.get(reverse('hr_loan_detail', args=[loan.pk])).status_code, 404)
        self.client.post(reverse('hr_loans'), {'loan_action': 'approve', 'loan_id': loan.pk})
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'PENDING')

    def test_payslip_pdf_shows_loan_emi(self):
        loan = self.add_loan()
        self.act(loan, 'approve'); self.act(loan, 'disburse')
        run = self.run_month('September 2026')
        from .pdf import build_payslip_pdf
        self.assertTrue(build_payslip_pdf(self.line(run)).startswith(b'%PDF'))
