"""Salary advance: recorded for one employee, recovered from that employee's salary only, as its own deduction."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .accounting_models import JournalEntry
from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .models_features import Loan
from .tests import make_company, make_employee, make_user

D = Decimal


class SalaryAdvanceTests(TestCase):
    def setUp(self):
        self.co = make_company('Advance Co')
        self.owner = make_user('advowner', 'COMPANY_OWNER', self.co)
        self.arun = make_employee(self.co, 'EPRO001', 'arun@example.com')
        self.other = make_employee(self.co, 'EPRO002', 'other@example.com')
        for e in (self.arun, self.other):
            SalaryStructure.objects.create(employee=e, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        self.client.force_login(self.owner)

    def give(self, emp=None, amount='10000', recovery='2000', on='2026-09-05'):
        r = self.client.post(reverse('hr_advances'), {'employee': (emp or self.arun).pk, 'amount': amount, 'monthly_recovery': recovery,
                                                      'paid_on': on, 'reference': 'UTR123'}, follow=True)
        self.assertEqual(r.status_code, 200)
        return Loan.objects.filter(employee=emp or self.arun, loan_type='SALARY_ADVANCE').order_by('-id').first()

    def run_month(self, month):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': month}, follow=True)
        return PayrollRun.objects.get(company=self.co, month=month)

    def line(self, run, emp=None):
        return PayrollRunLine.objects.get(payroll_run=run, employee=emp or self.arun)

    def release(self, run):
        for a in ('validate', 'approve', 'release'):
            self.client.post(reverse('payroll_combined'), {'action': a, 'run_id': run.pk}, follow=True)
        run.refresh_from_db()
        self.assertEqual(run.status, 'RELEASED')

    def test_record_posts_journal_and_links_to_employee(self):
        adv = self.give()
        self.assertEqual((adv.status, adv.employee, adv.loan_amount, adv.emi_amount), ('ACTIVE', self.arun, D('10000'), D('2000')))
        self.assertEqual(adv.reference_no, 'ADV-EPRO001-001')
        je = JournalEntry.objects.get(loan=adv)
        self.assertEqual(dict((l.head, (l.debit, l.credit)) for l in je.lines.all()),
                         {'ADVANCE_RECOVERY': (D('10000.00'), D('0.00')), 'BANK': (D('0.00'), D('10000.00'))})

    def test_deducted_as_its_own_line_and_only_from_that_employee(self):
        self.give()
        run = self.run_month('September 2026')
        arun, other = self.line(run), self.line(run, self.other)
        self.assertEqual((arun.advance_deduction, arun.loan_deduction), (D('2000.00'), D('0.00')))
        self.assertEqual(other.advance_deduction, D('0.00'))
        self.assertEqual(arun.total_earnings - arun.total_deductions, arun.net_pay)
        self.assertEqual(arun.total_deductions - other.total_deductions, D('2000.00'))

    def test_balance_changes_after_release_and_stops_at_zero(self):
        adv = self.give(amount='5000', recovery='2000')
        run = self.run_month('September 2026')
        self.assertEqual(adv.balance, D('5000.00'))
        self.release(run)
        self.assertEqual(adv.balance, D('3000.00'))
        self.release(self.run_month('October 2026'))
        self.assertEqual(adv.balance, D('1000.00'))
        last = self.run_month('November 2026')
        self.assertEqual(self.line(last).advance_deduction, D('1000.00'))     # only what is left
        self.release(last)
        self.assertEqual(adv.balance, D('0.00'))
        self.assertEqual(self.line(self.run_month('December 2026')).advance_deduction, D('0.00'))
        adv.refresh_from_db()
        self.assertEqual(adv.status, 'CLOSED')

    def test_reprocess_does_not_deduct_twice(self):
        self.give()
        run = self.run_month('September 2026')
        self.client.post(reverse('payroll_combined'), {'action': 'reprocess', 'run_id': run.pk}, follow=True)
        self.assertEqual(self.line(run).advance_deduction, D('2000.00'))

    def test_advance_and_loan_together_example(self):
        self.give()
        loan = Loan.objects.create(company=self.co, employee=self.arun, reference_no='LN-X', loan_type='PERSONAL', loan_amount=12000,
                                   tenure_months=4, emi_amount=3000, start_date='2026-09-01', status='ACTIVE')
        line = self.line(self.run_month('September 2026'))
        self.assertEqual((line.advance_deduction, line.loan_deduction), (D('2000.00'), D('3000.00')))
        self.assertEqual(line.total_deductions, line.pf + line.esi + line.tds + line.professional_tax + D('5000.00') + line.insurance_deduction + line.other_deductions)
        self.assertEqual(loan.status, 'ACTIVE')

    def test_multiple_advances_are_both_recovered(self):
        self.give(recovery='2000')
        self.give(amount='3000', recovery='1000', on='2026-09-20')
        self.assertEqual(self.line(self.run_month('September 2026')).advance_deduction, D('3000.00'))

    def test_salary_journal_credits_advance_ledger_separately_and_balances(self):
        self.give()
        run = self.run_month('September 2026')
        self.release(run)
        self.client.post(reverse('acc_journals'), {'action': 'post', 'run_id': run.pk}, follow=True)
        je = JournalEntry.objects.get(payroll_run=run, kind='SALARY')
        self.assertEqual(je.total_debit, je.total_credit)
        self.assertEqual(je.lines.get(head='ADVANCE_RECOVERY').credit, D('2000.00'))
        self.assertFalse(je.lines.filter(head='LOAN_RECOVERY').exists())

    def test_payslip_pdf_and_page_show_the_line(self):
        self.give()
        line = self.line(self.run_month('September 2026'))
        from .pdf import build_payslip_pdf
        self.assertTrue(build_payslip_pdf(line).startswith(b'%PDF'))
        self.assertContains(self.client.get(reverse('hr_advances')), 'EPRO001')

    def test_other_company_cannot_use_page_for_foreign_employee(self):
        self.client.force_login(make_user('advother', 'COMPANY_OWNER', make_company('Other Adv Co')))
        self.client.post(reverse('hr_advances'), {'employee': self.arun.pk, 'amount': '1000', 'monthly_recovery': '500', 'paid_on': '2026-09-05'})
        self.assertFalse(Loan.objects.filter(employee=self.arun, loan_type='SALARY_ADVANCE').exists())

    def test_bad_input_creates_nothing(self):
        self.client.post(reverse('hr_advances'), {'employee': self.arun.pk, 'amount': 'abc', 'monthly_recovery': '0', 'paid_on': 'x'})
        self.assertFalse(Loan.objects.filter(loan_type='SALARY_ADVANCE').exists())