"""PF, EPS, EDLI, admin and ESI rates are effective-dated rows, used by payroll and by the compliance page."""
import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, SalaryStructure
from .payroll_engine import _company_rates
from .statutory_rule_models import StatutoryRule
from .statutory_rules import employee_contributions, rates_in_force
from .tests import make_company, make_employee, make_user

DATE = datetime.date


class DatedRateTests(TestCase):
    def setUp(self):
        self.co = make_company('Rates Co')
        self.owner = make_user('rateowner', 'COMPANY_OWNER', self.co)
        self.client.force_login(self.owner)
        self.dec = (DATE(2026, 12, 1), DATE(2026, 12, 31))

    def test_default_contributions(self):
        c = employee_contributions(D('20000'), D('30000'), *self.dec, company=self.co)
        self.assertEqual((c['pf_wages'], c['pf_employee'], c['pf_employer'], c['eps'], c['epf']), (D('20000.00'), D('2400.00'), D('2400.00'), D('1666.00'), D('734.00')))
        self.assertEqual((c['edli'], c['admin']), (D('100.00'), D('100.00')))
        self.assertFalse(c['esi_eligible'])
        self.assertEqual((c['esi_employee'], c['esi_employer']), (D('0.00'), D('0.00')))

    def test_esi_for_a_low_paid_employee(self):
        c = employee_contributions(D('9000'), D('18000'), *self.dec, company=self.co)
        self.assertEqual((c['esi_employee'], c['esi_employer']), (D('135.00'), D('585.00')))

    def test_a_new_rate_applies_from_its_day_and_past_months_keep_the_old_one(self):
        StatutoryRule.objects.create(kind='PF_EE_PCT', effective_from=DATE(2027, 4, 1), value=D('10'))
        StatutoryRule.objects.create(kind='ESI_ER_PCT', effective_from=DATE(2027, 4, 1), value=D('3.00'))
        march = employee_contributions(D('20000'), D('18000'), DATE(2027, 3, 1), DATE(2027, 3, 31), self.co)
        april = employee_contributions(D('20000'), D('18000'), DATE(2027, 4, 1), DATE(2027, 4, 30), self.co)
        self.assertEqual((march['pf_employee'], march['esi_employer']), (D('2400.00'), D('585.00')))
        self.assertEqual((april['pf_employee'], april['esi_employer']), (D('2000.00'), D('540.00')))

    def test_esi_limit_row_is_respected_by_the_compliance_figures(self):
        StatutoryRule.objects.create(kind='ESI_LIMIT', effective_from=DATE(2026, 12, 1), value=D('25000'))
        c = employee_contributions(D('12000'), D('24000'), *self.dec, company=self.co)
        self.assertTrue(c['esi_eligible'])
        self.assertEqual(c['esi_employee'], D('180.00'))

    def test_payroll_uses_the_dated_employee_pf_rate(self):
        emp = make_employee(self.co, 'RT1', 'rt1@example.com')
        SalaryStructure.objects.create(employee=emp, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        StatutoryRule.objects.create(kind='PF_EE_PCT', effective_from=DATE(2026, 12, 1), value=D('10'))
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'December 2026'}, follow=True)
        line = PayrollRun.objects.get(company=self.co).lines.get()
        self.assertEqual(line.pf, D('2000.00'))
        self.assertEqual(_company_rates(self.co, DATE(2026, 11, 30))[0], D('0.12'))

    def test_without_rows_the_company_settings_percentage_still_works(self):
        from .models import CompanySettings
        CompanySettings.objects.update_or_create(company=self.co, defaults={'pf_percentage': D('11'), 'esi_percentage': D('0.75')})
        self.assertEqual(_company_rates(self.co, DATE(2026, 12, 31))[0], D('0.11'))

    def test_compliance_page_shows_employer_share_and_rates_and_no_fixed_numbers(self):
        emp = make_employee(self.co, 'RT2', 'rt2@example.com')
        SalaryStructure.objects.create(employee=emp, basic=9000, hra=3000, conveyance=1000, special_allowance=5000)
        page = self.client.get(reverse('statutory_compliance'))
        self.assertContains(page, 'id="ratesInForce"')
        self.assertContains(page, 'PF employer')
        self.assertContains(page, 'ESI employer')
        self.assertContains(page, 'ESI - employer contribution')
        self.assertEqual(page.context['rows'][0]['c']['esi_employer'], D('585.00'))

    def test_rates_page_can_add_a_rate_and_lists_all_kinds(self):
        page = self.client.get(reverse('statutory_rules'))
        self.assertContains(page, 'PF - employee contribution')
        self.assertContains(page, 'EDLI contribution')
        self.client.post(reverse('statutory_rules'), {'act': 'add', 'kind': 'EDLI_PCT', 'effective_from': '2027-04-01', 'value': '0.60'})
        self.assertTrue(StatutoryRule.objects.filter(kind='EDLI_PCT', value=D('0.60')).exists())
        out = {r['kind']: r['value'] for r in rates_in_force(DATE(2027, 5, 1), self.co)}
        self.assertEqual(out['EDLI_PCT'], D('0.60'))
        self.assertEqual(rates_in_force(DATE(2027, 3, 1), self.co)[5]['value'], D('0.5'))
