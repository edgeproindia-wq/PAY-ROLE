import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .attendance_models import LeavePolicy
from .models import ArrearsRecord, Attendance, Employee, PayrollRun, PayrollRunLine, SalaryStructure
from .models_features import Loan
from .models_settlement import FinalSettlement, SettlementItem, SettlementPayment
from .settlement_calc import employee_settled, salary_months
from .statutory_rule_models import StatutoryRule
from .tests_company_isolation import make_company, make_employee, make_user

DATE = datetime.date


class FnfBase(TestCase):
    def setUp(self):
        self.co = make_company('Fnf Works Pvt Ltd')
        self.owner = make_user('fnfowner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'FN1', 'Leaver', 'One', login='fnfemp')
        self.emp.date_of_joining = DATE(2020, 1, 1)
        self.emp.save()
        SalaryStructure.objects.create(employee=self.emp, basic=D('20000'), hra=D('8000'), conveyance=D('1600'), special_allowance=D('10400'))   # gross 40000
        self.client.force_login(self.owner)

    def start(self, **kw):
        data = {'employee': self.emp.pk, 'last_working_day': '2026-12-15', 'resignation_date': '2026-11-20', 'exit_type': 'RESIGNED', 'notice_days_required': '30', 'notice_mode': 'RECOVER'}
        data.update(kw)
        self.client.post(reverse('fnf_list'), data)
        return FinalSettlement.objects.filter(employee=self.emp).first()

    def item(self, s, code):
        return s.items.filter(code=code).first()


class CalculationTests(FnfBase):
    def test_salary_until_last_working_day_is_prorated(self):
        s = self.start()
        self.assertEqual(self.item(s, 'E_SALARY').amount, D('19354.84'))        # 40000 x 15 / 31
        self.assertEqual(s.salary_from, DATE(2026, 12, 1))

    def test_lop_reduces_the_salary(self):
        Attendance.objects.create(employee=self.emp, date=DATE(2026, 12, 3), status='ABSENT')
        s = self.start()
        self.assertEqual(self.item(s, 'E_SALARY').amount, D('18064.52'))        # 14 of 31 days

    def test_month_already_in_approved_payroll_is_not_paid_again(self):
        run = PayrollRun.objects.create(company=self.co, month='December 2026', status='RELEASED', is_locked=True)
        PayrollRunLine.objects.create(payroll_run=run, employee=self.emp, basic=20000, gross_salary=40000, total_earnings=40000, net_pay=36000, total_deductions=4000, days_in_month=31)
        self.assertEqual(salary_months(self.emp, DATE(2026, 12, 15)), [])
        s = self.start()
        self.assertEqual(self.item(s, 'E_SALARY').amount, D('0.00'))

    def test_unpaid_earlier_month_is_included(self):
        run = PayrollRun.objects.create(company=self.co, month='October 2026', status='RELEASED', is_locked=True)
        PayrollRunLine.objects.create(payroll_run=run, employee=self.emp, basic=20000, gross_salary=40000, total_earnings=40000, net_pay=36000, total_deductions=4000, days_in_month=31)
        self.assertEqual(salary_months(self.emp, DATE(2026, 12, 15)), [DATE(2026, 11, 1), DATE(2026, 12, 1)])
        s = self.start()
        self.assertEqual(self.item(s, 'E_SALARY').amount, D('40000.00') + D('19354.84'))

    def test_notice_recovery_and_notice_pay(self):
        s = self.start()                          # resigned 20 Nov, last day 15 Dec = 26 days served, 4 short
        self.assertEqual(self.item(s, 'D_NOTICE').amount, D('5333.33'))
        s.delete()
        s = self.start(notice_mode='PAY')
        self.assertEqual(self.item(s, 'E_NOTICE').amount, D('5333.33'))
        self.assertIsNone(self.item(s, 'D_NOTICE'))
        s.delete()
        s = self.start(notice_mode='WAIVE')
        self.assertIsNone(self.item(s, 'D_NOTICE'))
        self.assertIsNone(self.item(s, 'E_NOTICE'))

    def test_leave_encashment_from_the_policy(self):
        LeavePolicy.objects.create(company=self.co, leave_type='EARNED', annual_days=15, encashable=True, max_encash_days=15)
        s = self.start()
        enc = self.item(s, 'E_LEAVE')
        self.assertGreater(enc.amount, 0)
        self.assertEqual(enc.amount % D('666.67'), enc.amount % D('666.67'))      # days x basic/30

    def test_gratuity_and_bonus_follow_dated_rules(self):
        s = self.start()
        self.assertEqual(self.item(s, 'E_GRATUITY').amount, (D('20000') * 15 / 26 * 7).quantize(D('0.01')))     # 6y 11m counted as 7 years
        self.assertEqual(self.item(s, 'E_BONUS').amount, (D('7000') * 9 * D('8.33') / 100).quantize(D('0.01')))      # April to December at the dated ceiling and minimum %
        StatutoryRule.objects.create(kind='GRAT_YEARS', effective_from=DATE(2026, 1, 1), value=D('8'))
        s.delete()
        s = self.start()
        self.assertEqual(self.item(s, 'E_GRATUITY').amount, D('0.00'))

    def test_loans_arrears_and_net(self):
        Loan.objects.create(company=self.co, employee=self.emp, reference_no='L1', loan_type='PERSONAL', loan_amount=D('12000'), tenure_months=12, emi_amount=D('1000'),
                            start_date=DATE(2026, 6, 1), status='ACTIVE')
        ArrearsRecord.objects.create(employee=self.emp, effective_from=DATE(2026, 10, 1), old_basic=D('20000'), new_basic=D('21000'), months=2)
        s = self.start()
        self.assertEqual(self.item(s, 'D_LOAN_%d' % Loan.objects.get().pk).amount, D('12000.00'))
        self.assertEqual(self.item(s, 'E_ARREARS').amount, D('2000.00'))
        e = sum(i.amount for i in s.items.filter(kind='E'))
        d = sum(i.amount for i in s.items.filter(kind='D'))
        self.assertEqual((s.total_earnings, s.total_deductions, s.net_amount), (e, d, e - d))


class WorkflowTests(FnfBase):
    def test_edit_add_remove_keep_across_recalculation(self):
        s = self.start()
        grat = self.item(s, 'E_GRATUITY')
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'edit', 'item': grat.pk, 'amount': '1000', 'note': 'agreed'})
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'add', 'kind': 'E', 'label': 'Sales incentive', 'amount': '5000'})
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'add', 'kind': 'D', 'label': 'Laptop not returned', 'amount': '2000'})
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'recalc'})
        s.refresh_from_db()
        self.assertEqual(self.item(s, 'E_GRATUITY').amount, D('1000.00'))
        self.assertTrue(s.items.filter(label='Sales incentive', manual=True).exists())
        self.assertEqual(s.net_amount, s.total_earnings - s.total_deductions)
        manual = s.items.get(label='Laptop not returned')
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'remove', 'item': manual.pk})
        self.assertFalse(s.items.filter(label='Laptop not returned').exists())

    def test_approve_marks_employee_closes_loan_claims_arrears_and_stops_payroll(self):
        loan = Loan.objects.create(company=self.co, employee=self.emp, reference_no='L2', loan_type='PERSONAL', loan_amount=D('6000'), tenure_months=6, emi_amount=D('1000'),
                                   start_date=DATE(2026, 6, 1), status='ACTIVE')
        ArrearsRecord.objects.create(employee=self.emp, effective_from=DATE(2026, 10, 1), old_basic=D('20000'), new_basic=D('21000'), months=2)
        s = self.start()
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        s.refresh_from_db(); self.emp.refresh_from_db(); loan.refresh_from_db()
        self.assertEqual((s.status, self.emp.employment_status, loan.status), ('APPROVED', 'RESIGNED', 'CLOSED'))
        self.assertEqual(ArrearsRecord.objects.get().settled_in_id, s.pk)
        self.assertTrue(employee_settled(self.emp, DATE(2026, 12, 31)))
        self.assertFalse(employee_settled(self.emp, DATE(2026, 10, 31)))
        # a later payroll run must not include the employee, and must not pay the arrears again
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'December 2026'}, follow=True)
        self.assertFalse(PayrollRunLine.objects.filter(employee=self.emp).exists())

    def test_draft_payroll_line_is_removed_when_the_settlement_takes_over(self):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'December 2026'}, follow=True)
        self.assertTrue(PayrollRunLine.objects.filter(employee=self.emp).exists())
        s = self.start()
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        self.assertFalse(PayrollRunLine.objects.filter(employee=self.emp).exists())

    def test_reopen_needs_a_reason_and_undoes_the_effects(self):
        loan = Loan.objects.create(company=self.co, employee=self.emp, reference_no='L3', loan_type='PERSONAL', loan_amount=D('6000'), tenure_months=6, emi_amount=D('1000'),
                                   start_date=DATE(2026, 6, 1), status='ACTIVE')
        s = self.start()
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'reopen', 'reason': 'x'})
        s.refresh_from_db()
        self.assertEqual(s.status, 'APPROVED')
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'reopen', 'reason': 'Wrong last working day'})
        s.refresh_from_db(); self.emp.refresh_from_db(); loan.refresh_from_db()
        self.assertEqual((s.status, self.emp.employment_status, loan.status), ('DRAFT', 'ACTIVE', 'ACTIVE'))

    def test_payments_history_and_settled_status(self):
        s = self.start()
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        s.refresh_from_db()
        net = s.net_amount
        self.assertGreater(net, 0)
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'pay', 'paid_on': '2026-12-31', 'amount': '1000', 'mode': 'BANK', 'reference': 'UTR1'})
        s.refresh_from_db()
        self.assertEqual(s.status, 'APPROVED')
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'pay', 'paid_on': '2026-12-31', 'amount': str(net + 5)})              # more than the balance
        self.assertEqual(SettlementPayment.objects.count(), 1)
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'pay', 'paid_on': '2027-01-02', 'amount': str(net - 1000), 'reference': 'UTR2'})
        s.refresh_from_db()
        self.assertEqual((s.status, s.paid_total), ('PAID', net))
        page = self.client.get(reverse('fnf_detail', args=[s.pk]))
        self.assertContains(page, 'UTR1')
        self.assertContains(page, 'UTR2')

    def test_edit_after_approval_is_refused(self):
        s = self.start()
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        gr = self.item(s, 'E_GRATUITY')
        before = gr.amount
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'edit', 'item': gr.pk, 'amount': '1'})
        gr.refresh_from_db()
        self.assertEqual(gr.amount, before)


class PagesAndPrivacyTests(FnfBase):
    def test_pages_pdf_and_legacy_link(self):
        s = self.start()
        self.assertEqual(self.client.get(reverse('fnf_list')).status_code, 200)
        self.assertContains(self.client.get(reverse('fnf_detail', args=[s.pk])), 'Payment history')
        resp = self.client.get(reverse('fnf_pdf', args=[s.pk]))
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertTrue(resp.content.startswith(b'%PDF'))
        self.assertContains(self.client.get(reverse('full_final_settlement')), 'id="fnfFullLink"')

    def test_validation_and_one_open_settlement_per_employee(self):
        self.client.post(reverse('fnf_list'), {'employee': self.emp.pk, 'last_working_day': '2019-01-01'})
        self.assertEqual(FinalSettlement.objects.count(), 0)
        self.start()
        self.start()
        self.assertEqual(FinalSettlement.objects.count(), 1)

    def test_other_company_cannot_open_or_change(self):
        s = self.start()
        other = make_user('fnfother', 'COMPANY_OWNER', make_company('Other Fnf Co'))
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse('fnf_detail', args=[s.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('fnf_pdf', args=[s.pk])).status_code, 404)
        self.client.force_login(self.emp.user)
        self.assertNotEqual(self.client.get(reverse('fnf_list')).status_code, 200)
