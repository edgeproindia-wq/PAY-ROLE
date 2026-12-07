import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, SalaryStructure
from .models_statutory2 import (CompanyStatutory, EmployeeStatutory, LWFRate, MinimumWage, StatePTSlab, StatutoryChallan, TaxYearRule)
from .payroll_engine import annual_tax, tax_year_for_period
from .statutory_phase2 import amounts_for, due_date, exceptions, gratuity_rows, bonus_rows, obligations
from .statutory_rule_models import StatutoryRule
from .tests import make_company, make_employee, make_user

DATE = datetime.date
URLS = ['stat_center', 'stat_files', 'stat_state_rates', 'stat_profiles', 'stat_gratuity', 'stat_bonus', 'stat_minwage', 'stat_reports', 'stat_tds']


class Base(TestCase):
    def setUp(self):
        self.co = make_company('Phase2 Co')
        self.owner = make_user('p2owner', 'COMPANY_OWNER', self.co)
        self.client.force_login(self.owner)
        self.emp = make_employee(self.co, 'P2E1', 'p2e1@example.com')
        self.emp.pan_number = 'ABCDE1234F'
        self.emp.save()
        SalaryStructure.objects.create(employee=self.emp, basic=9000, hra=3000, conveyance=1000, special_allowance=5000)
        self.owner_client = self.client

    def run_payroll(self, month='October 2026'):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': month}, follow=True)
        run = PayrollRun.objects.get(company=self.co, month=month)
        for a in ('validate', 'approve'):
            self.client.post(reverse('payroll_combined'), {'action': a, 'run_id': run.pk}, follow=True)
        run.refresh_from_db()
        return run


class PagesTests(Base):
    def test_every_page_loads_for_the_owner(self):
        for name in URLS:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_employee_and_other_roles_are_blocked(self):
        emp_user = make_user('p2plain', 'EMPLOYEE', self.co)
        self.client.force_login(emp_user)
        for name in URLS:
            self.assertNotEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_compliance_page_links_to_the_center(self):
        self.assertContains(self.client.get(reverse('statutory_compliance')), 'id="complianceCenterLink"')

    def test_rates_display_has_no_scientific_notation(self):
        page = self.client.get(reverse('statutory_compliance'))
        self.assertNotContains(page, 'E+')


class DueDateAndChallanTests(Base):
    def test_due_day_is_a_dated_rule(self):
        self.assertEqual(due_date('PF', DATE(2026, 10, 1)), DATE(2026, 11, 15))
        StatutoryRule.objects.create(kind='DUE_PF', effective_from=DATE(2026, 12, 1), value=D('20'))
        self.assertEqual(due_date('PF', DATE(2026, 10, 1)), DATE(2026, 11, 15))
        self.assertEqual(due_date('PF', DATE(2026, 11, 1)), DATE(2026, 12, 20))
        self.assertEqual(due_date('TDS', DATE(2027, 1, 1)), DATE(2027, 2, 7))

    def test_payable_amounts_and_status_flow(self):
        self.run_payroll('October 2026')
        amounts, has = amounts_for(self.co, DATE(2026, 10, 1), DATE(2026, 10, 31))
        self.assertTrue(has)
        self.assertEqual(amounts['PF'], D('1080.00') + D('1080.00') + D('45.00') + D('45.00'))
        self.assertEqual(amounts['ESI'], D('135.00') + D('585.00'))
        rows = {r['kind']: r for r in obligations(self.co, [DATE(2026, 10, 1)])}
        self.assertEqual(rows['PF']['status'], 'Overdue')              # today is after 15 Nov 2026
        self.client.post(reverse('stat_center'), {'act': 'pay', 'kind': 'PF', 'month': '2026-10', 'paid_on': '2026-11-10', 'amount': '2250', 'reference': 'TRRN1'})
        rows = {r['kind']: r for r in obligations(self.co, [DATE(2026, 10, 1)])}
        self.assertEqual(rows['PF']['status'], 'Paid')
        self.client.post(reverse('stat_center'), {'act': 'pay', 'kind': 'ESI', 'month': '2026-10', 'paid_on': '2026-11-10', 'amount': '100'})
        rows = {r['kind']: r for r in obligations(self.co, [DATE(2026, 10, 1)])}
        self.assertEqual(rows['ESI']['status'], 'Part paid')
        ch = StatutoryChallan.objects.get(company=self.co, kind='PF')
        self.client.post(reverse('stat_center'), {'act': 'unpay', 'pk': ch.pk})
        self.assertFalse(StatutoryChallan.objects.filter(kind='PF').exists())

    def test_overdue_shows_in_alerts(self):
        self.run_payroll('October 2026')
        found = [a for a in exceptions(self.co, DATE(2026, 10, 1), DATE(2026, 10, 31)) if 'not paid' in a[2]]
        self.assertTrue(found)

    def test_challans_are_private_to_each_company(self):
        other = make_company('Other Co')
        StatutoryChallan.objects.create(company=other, kind='PF', month=DATE(2026, 10, 1), amount_paid=5, paid_on=DATE(2026, 11, 1))
        self.assertEqual(obligations(self.co, [DATE(2026, 10, 1)]), [])


class FilesAndAlertsTests(Base):
    def test_ecr_needs_uan_and_downloads_when_present(self):
        self.run_payroll('October 2026')
        page = self.client.get(reverse('stat_files') + '?month=2026-10')
        self.assertContains(page, 'No UAN')
        self.client.post(reverse('stat_profiles'), {f'uan_{self.emp.pk}': '100200300400', f'esi_{self.emp.pk}': '1234567890', f'state_{self.emp.pk}': 'Tamil Nadu', f'cat_{self.emp.pk}': 'SKILLED'})
        resp = self.client.get(reverse('stat_files') + '?month=2026-10&download=ecr')
        text = resp.content.decode()
        self.assertTrue(text.startswith('100200300400#~#Test Employee#~#18000#~#9000#~#9000#~#9000#~#1080#~#750#~#330#~#0#~#0'))
        esi = self.client.get(reverse('stat_files') + '?month=2026-10&download=esi').content.decode()
        self.assertIn('1234567890', esi)
        self.assertIn('135.00', esi)

    def test_missing_pan_uan_alerts(self):
        self.run_payroll('October 2026')
        texts = ' '.join(a[2] for a in exceptions(self.co, DATE(2026, 10, 1), DATE(2026, 10, 31)))
        self.assertIn('UAN is missing', texts)
        self.assertIn('ESI IP number is missing', texts)


class StateRatesTests(Base):
    def test_state_pt_slabs_are_dated_and_used_by_payroll(self):
        self.client.post(reverse('stat_state_rates'), {'act': 'cs', 'state': 'Karnataka', 'lwf_applicable': 'yes'})
        self.client.post(reverse('stat_state_rates'), {'act': 'pt', 'state': 'Karnataka', 'effective_from': '2026-04-01', 'min_gross': '15000', 'amount': '200', 'feb_amount': '300'})
        self.client.post(reverse('stat_state_rates'), {'act': 'pt', 'state': 'Karnataka', 'effective_from': '2026-11-01', 'min_gross': '15000', 'amount': '250'})
        self.assertEqual(StatePTSlab.objects.count(), 2)
        run_oct = self.run_payroll('October 2026')
        self.assertEqual(run_oct.lines.get().professional_tax, D('200.00'))
        run_nov = self.run_payroll('November 2026')
        self.assertEqual(run_nov.lines.get().professional_tax, D('250.00'))

    def test_without_state_slabs_the_old_company_slabs_still_work(self):
        from .models_features import ProfessionalTaxSlab
        ProfessionalTaxSlab.objects.create(company=self.co, min_monthly_gross=0, monthly_amount=D('150'))
        self.assertEqual(self.run_payroll('October 2026').lines.get().professional_tax, D('150.00'))

    def test_lwf_in_payable_only_in_its_months(self):
        CompanyStatutory.objects.create(company=self.co, state='Karnataka', lwf_applicable=True)
        LWFRate.objects.create(company=self.co, state='Karnataka', effective_from=DATE(2026, 1, 1), employee_amount=D('20'), employer_amount=D('40'), months='12')
        self.run_payroll('October 2026')
        self.assertEqual(amounts_for(self.co, DATE(2026, 10, 1), DATE(2026, 10, 31))[0]['LWF'], D('0.00'))
        self.run_payroll('December 2026')
        self.assertEqual(amounts_for(self.co, DATE(2026, 12, 1), DATE(2026, 12, 31))[0]['LWF'], D('60.00'))

    def test_minimum_wage_check(self):
        EmployeeStatutory.objects.create(employee=self.emp, state='Karnataka', skill_category='SKILLED')
        MinimumWage.objects.create(company=self.co, state='Karnataka', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('20000'))
        self.assertContains(self.client.get(reverse('stat_minwage')), 'Below minimum wage')
        MinimumWage.objects.create(company=self.co, state='Karnataka', category='SKILLED', effective_from=DATE(2026, 6, 1), monthly_amount=D('15000'))
        self.assertContains(self.client.get(reverse('stat_minwage')), 'OK')

    def test_bad_numbers_save_nothing(self):
        self.client.post(reverse('stat_state_rates'), {'act': 'pt', 'state': 'X', 'effective_from': '2026-04-01', 'min_gross': 'abc', 'amount': ''})
        self.assertEqual(StatePTSlab.objects.count(), 0)


class GratuityBonusTests(Base):
    def test_gratuity_uses_dated_rules(self):
        self.emp.date_of_joining = DATE(2020, 1, 1)
        self.emp.save()
        rows, need = gratuity_rows(self.co, DATE(2026, 12, 1))
        r = rows[0]
        self.assertTrue(r['eligible'])
        self.assertEqual(r['counted'], 7)                     # 6 years 11 months -> 7
        self.assertEqual(r['payable'], (D('9000') * 15 / 26 * 7).quantize(D('0.01')))
        StatutoryRule.objects.create(kind='GRAT_YEARS', effective_from=DATE(2026, 1, 1), value=D('8'))
        rows, need = gratuity_rows(self.co, DATE(2026, 12, 1))
        self.assertFalse(rows[0]['eligible'])
        self.assertEqual(rows[0]['payable'], D('0'))

    def test_bonus_is_capped_by_the_dated_wage_ceiling(self):
        rows, elig, calc = bonus_rows(self.co, 2026, D('8.33'))
        r = rows[0]
        self.assertEqual((r['months'], r['wage']), (12, D('7000')))
        self.assertEqual(r['amount'], (D('7000') * 12 * D('8.33') / 100).quantize(D('0.01')))
        StatutoryRule.objects.create(kind='BONUS_CALC', effective_from=DATE(2026, 4, 1), value=D('9000'))
        self.assertEqual(bonus_rows(self.co, 2026, D('8.33'))[0][0]['wage'], D('9000'))
        page = self.client.get(reverse('stat_bonus') + '?fy=2026&pct=50')
        self.assertContains(page, 'maximum 20%')


class ReportsAndTaxTests(Base):
    def test_reports_and_csv(self):
        self.run_payroll('October 2026')
        for kind in ('wages', 'pf', 'esi', 'pt', 'tds'):
            for period in ('month', 'quarter', 'year'):
                self.assertEqual(self.client.get(reverse('stat_reports') + f'?report={kind}&period={period}&month=2026-10').status_code, 200)
        csv_text = self.client.get(reverse('stat_reports') + '?report=pf&period=quarter&month=2026-10&csv=1').content.decode()
        self.assertIn('Employee PF', csv_text)
        self.assertIn('1080.00', csv_text)

    def test_tax_year_row_replaces_the_builtin_table(self):
        self.assertEqual(tax_year_for_period((DATE(2027, 5, 1), DATE(2027, 5, 31))), '2026-27')
        resp = self.client.post(reverse('stat_tds'), {'tax_year': '2027-28', 'standard_deduction': '100000', 'rebate_limit': '1500000', 'cess_percent': '4', 'slabs': '500000:0\n1000000:10\n:20'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(tax_year_for_period((DATE(2027, 5, 1), DATE(2027, 5, 31))), '2027-28')
        self.assertEqual(annual_tax(D('1400000'), '2027-28'), D('0.00'))               # inside the rebate limit
        self.assertEqual(annual_tax(D('2100000'), '2027-28'), D('260000.00'))     # taxable 20L: 5L-10L at 10% + 10L-20L at 20% = 2.5L, plus 4% cess
        self.assertGreater(annual_tax(D('2100000'), '2027-28'), 0)
        self.assertContains(self.client.get(reverse('stat_tds')), '2027-28')

    def test_bad_tax_rows_are_rejected(self):
        self.client.post(reverse('stat_tds'), {'tax_year': '2027-28', 'standard_deduction': '100000', 'rebate_limit': '1', 'slabs': '500000:0\n1000000:10'})
        self.assertFalse(TaxYearRule.objects.exists())

    def test_tds_page_projects_the_year(self):
        self.run_payroll('October 2026')
        page = self.client.get(reverse('stat_tds'))
        self.assertContains(page, 'Annual TDS projection')
        self.assertContains(page, 'ABCDE1234F')
