"""Payroll fixes: negative net pay, ESI contribution period, employer PF/ESI, F&F reimbursements, explanation pages.
The GoldenCases class holds worked examples with the answer calculated by hand, for the accountant to confirm."""
import datetime
from decimal import Decimal as D
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine, Reimbursement, SalaryStructure
from .models_settlement import FinalSettlement
from .payroll_engine import build_run_lines, pf_wage_for_month
from .tests_company_isolation import make_company, make_employee, make_released_run, make_user

DATE = datetime.date


class Base(TestCase):
    def setUp(self):
        self.co = make_company('Fix13 Co')
        self.owner = make_user('fx13owner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'FX1', 'Fixone', 'Person', login='fx13emp')
        SalaryStructure.objects.create(employee=self.emp, basic=D('20000'), hra=D('8000'), conveyance=D('1600'), special_allowance=D('10400'))   # gross 40000
        self.client.force_login(self.owner)

    def process(self, month, emp=None):
        run = PayrollRun.objects.create(company=self.co, month=month, status='DRAFT')
        build_run_lines(run, [emp or self.emp])
        return run, PayrollRunLine.objects.get(payroll_run=run, employee=emp or self.emp)

    def high_paid(self, code='FX2'):
        e = make_employee(self.co, code, 'High', code)
        SalaryStructure.objects.create(employee=e, basic=D('15000'), hra=D('6000'), conveyance=D('1600'), special_allowance=D('2400'))      # gross 25000: above the ESI limit
        return e


class NegativeNetTests(Base):
    def test_negative_net_is_kept_and_stops_validation(self):
        with mock.patch('payroll_app.payroll_extras.insurance_deduction', return_value=D('99999')):
            run, line = self.process('June 2026')
        self.assertLess(line.net_pay, 0)
        self.assertEqual(line.net_pay, line.total_earnings - line.total_deductions)
        from .payroll_checks import run_checks
        self.assertIn('NEGATIVE_NET', [i.code for i in run_checks(run)])


class EsiPeriodTests(Base):
    def test_cover_continues_inside_the_contribution_period(self):
        e = self.high_paid()
        _r, prior = make_released_run(self.co, e, 'PS-FX-1', month='May 2026')
        PayrollRunLine.objects.filter(pk=prior.pk).update(esi=D('100'))
        _run, line = self.process('June 2026', e)
        self.assertGreater(line.esi, 0)                          # was covered in May, so still covered in June

    def test_no_earlier_cover_means_no_esi_above_the_limit(self):
        _run, line = self.process('June 2026', self.high_paid())
        self.assertEqual(line.esi, D('0.00'))

    def test_new_period_starts_fresh(self):
        e = self.high_paid()
        _r, prior = make_released_run(self.co, e, 'PS-FX-2', month='September 2026')
        PayrollRunLine.objects.filter(pk=prior.pk).update(esi=D('100'))
        _run, line = self.process('October 2026', e)             # October starts a new period
        self.assertEqual(line.esi, D('0.00'))

    def test_period_start_dates(self):
        from .fixes_module13 import esi_period_start
        self.assertEqual(esi_period_start(DATE(2026, 6, 30)), DATE(2026, 4, 1))
        self.assertEqual(esi_period_start(DATE(2026, 10, 1)), DATE(2026, 10, 1))
        self.assertEqual(esi_period_start(DATE(2027, 2, 28)), DATE(2026, 10, 1))


class EmployerShareTests(Base):
    def test_unset_percentages_use_the_statutory_rates(self):
        from .fixes_module13 import employer_share_rates
        base_pf, base_esi, emp_pf, emp_esi = employer_share_rates(self.co)
        self.assertEqual((emp_pf, emp_esi), (D('12'), D('3.25')))
        self.assertEqual((base_pf, base_esi), (D('12'), D('0.75')))

    def test_journal_figures_include_employer_pf_without_any_setting(self):
        from .accounting import run_figures
        run, line = make_released_run(self.co, self.emp, 'PS-FX-3')
        PayrollRunLine.objects.filter(pk=line.pk).update(pf=D('1800'), esi=D('150'))
        fig = run_figures(self.co, run)
        self.assertEqual(fig['employer_pf'], D('1800.00'))       # employer 12% on the same wage
        self.assertEqual(fig['employer_esi'], D('650.00'))       # 150 x 3.25 / 0.75

    def test_a_saved_percentage_still_wins(self):
        from .accounting_models import AccountingSettings
        from .fixes_module13 import employer_share_rates
        AccountingSettings.objects.create(company=self.co, employer_pf_percent=D('10'), employer_esi_percent=D('2'))
        self.assertEqual(employer_share_rates(self.co)[2:], (D('10'), D('2')))


class SettlementReimbursementTests(Base):
    def start(self):
        self.emp.date_of_joining = DATE(2020, 1, 1)
        self.emp.save()
        self.client.post(reverse('fnf_list'), {'employee': self.emp.pk, 'last_working_day': '2026-12-15', 'resignation_date': '2026-11-20',
                                               'exit_type': 'RESIGNED', 'notice_days_required': '30', 'notice_mode': 'RECOVER'})
        return FinalSettlement.objects.get(employee=self.emp)

    def test_unpaid_reimbursement_is_paid_once_through_the_settlement(self):
        claim = Reimbursement.objects.create(employee=self.emp, category='TRAVEL', amount=D('750'), date=DATE(2026, 11, 5), status='APPROVED')
        Reimbursement.objects.create(employee=self.emp, category='FOOD', amount=D('999'), date=DATE(2026, 11, 6), status='PENDING')
        s = self.start()
        self.assertEqual(s.items.get(code='E_REIMB').amount, D('750.00'))     # pending claims are not included
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'approve'})
        claim.refresh_from_db()
        self.assertEqual(claim.settled_in_id, s.pk)
        self.client.post(reverse('fnf_detail', args=[s.pk]), {'act': 'reopen', 'reason': 'Wrong last working day'})
        claim.refresh_from_db()
        self.assertIsNone(claim.settled_in_id)

    def test_a_settled_claim_is_not_picked_up_by_payroll(self):
        s = self.start()
        Reimbursement.objects.create(employee=self.emp, category='TRAVEL', amount=D('400'), date=DATE(2026, 11, 5), status='APPROVED', settled_in=s)
        _run, line = self.process('November 2026')
        self.assertEqual(line.reimbursements, D('0.00'))


class PageTests(Base):
    def test_explain_page_shows_every_figure_and_matches(self):
        _run, line = self.process('June 2026')
        r = self.client.get(reverse('fx_explain', args=[line.pk]))
        self.assertEqual(r.status_code, 200)
        for word in ('Gross salary', 'PF (employee)', 'ESI (employee)', 'Income tax (TDS)', 'Net pay'):
            self.assertContains(r, word)
        from .fixes_module13 import explain_line
        rows = {row[0]: row for row in explain_line(line)}
        self.assertEqual(rows['PF (employee)'][4], 'OK')
        self.assertEqual(rows['ESI (employee)'][4], 'OK')

    def test_explain_flags_a_figure_that_no_longer_matches_the_rules(self):
        _run, line = self.process('June 2026')
        PayrollRunLine.objects.filter(pk=line.pk).update(pf=D('5000'))
        line.refresh_from_db()
        from .fixes_module13 import explain_line
        self.assertEqual({row[0]: row for row in explain_line(line)}['PF (employee)'][4], 'CHECK')

    def test_explain_is_company_scoped(self):
        _run, line = self.process('June 2026')
        other = make_company('Other Fix13')
        self.client.force_login(make_user('fx13other', 'COMPANY_OWNER', other))
        self.assertEqual(self.client.get(reverse('fx_explain', args=[line.pk])).status_code, 404)

    def test_list_coverage_and_settings_centre_open(self):
        self.process('June 2026')
        for name in ('fx_explain_list', 'fx_coverage', 'fx_settings_centre'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertContains(self.client.get(reverse('fx_settings_centre')), 'Leave ledger')

    def test_employee_cannot_open_them(self):
        self.client.force_login(self.emp.user)
        for name in ('fx_explain_list', 'fx_coverage', 'fx_settings_centre'):
            self.assertNotEqual(self.client.get(reverse(name)).status_code, 200, name)


class GoldenCases(Base):
    """Worked examples, calculated by hand. For the accountant to confirm before live filing."""

    def test_pf_stays_on_the_ceiling_before_the_september_2026_change(self):
        # basic 20,000 is above the 15,000 ceiling: PF wage 15,000 x 12% = 1,800.00
        _run, line = self.process('June 2026')
        self.assertEqual(line.pf, D('1800.00'))

    def test_pf_wage_of_the_month_the_ceiling_changes(self):
        # 1-16 Sep at 15,000 and 17-30 Sep at 20,000 (basic 20,000 is under the new 25,000 ceiling): (15000x16 + 20000x14) / 30
        wage = pf_wage_for_month(D('20000'), DATE(2026, 9, 1), DATE(2026, 9, 30))
        self.assertEqual(wage.quantize(D('0.01')), D('17333.33'))

    def test_full_month_payslip(self):
        # gross 40,000, no loss of pay: PF 1,800.00, no ESI (above 21,000), TDS nil under the 12 lakh rebate, net 38,200.00
        _run, line = self.process('June 2026')
        self.assertEqual((line.esi, line.tds, line.net_pay), (D('0.00'), D('0.00'), D('38200.00')))

    def test_esi_within_the_limit(self):
        # gross 20,000: ESI 0.75% = 150.00
        e = make_employee(self.co, 'FX9', 'Low', 'Paid')
        SalaryStructure.objects.create(employee=e, basic=D('10000'), hra=D('4000'), conveyance=D('1600'), special_allowance=D('4400'))
        _run, line = self.process('June 2026', e)
        self.assertEqual((line.pf, line.esi), (D('1200.00'), D('150.00')))