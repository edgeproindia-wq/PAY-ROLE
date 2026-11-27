import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .payroll_engine import ESI_GROSS_LIMIT, PF_WAGE_CEILINGS, pf_ceiling_on, pf_wage_for_month
from .statutory_rule_models import StatutoryRule
from .statutory_rules import esi_limit_on, table_for
from .tests import make_company, make_user

DATE = datetime.date


class StatutoryRateTests(TestCase):
    def setUp(self):
        from .models import User
        role = [r[0] for r in User._meta.get_field('role').choices if 'OWNER' in r[0].upper() or 'COMPANY' in r[0].upper()][0]
        self.c = make_company('Acme')
        self.owner = make_user('own', role, self.c)
        self.client.force_login(self.owner)

    def test_nothing_changes_until_a_row_is_added(self):
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 16)), D('15000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 17)), D('25000'))
        self.assertEqual(esi_limit_on(DATE(2026, 1, 1)), ESI_GROSS_LIMIT)
        self.assertEqual(table_for('PF_CEILING'), sorted(PF_WAGE_CEILINGS))

    def test_a_saved_pf_row_is_used_from_its_day_only(self):
        StatutoryRule.objects.create(kind='PF_CEILING', effective_from=DATE(2027, 4, 1), value=D('30000'))
        self.assertEqual(pf_ceiling_on(DATE(2027, 3, 31)), D('25000'))
        self.assertEqual(pf_ceiling_on(DATE(2027, 4, 1)), D('30000'))
        # a whole month from the new day uses the new ceiling; a month before it keeps the old one
        self.assertEqual(pf_wage_for_month(D('40000'), DATE(2027, 4, 1), DATE(2027, 4, 30)), D('30000'))
        self.assertEqual(pf_wage_for_month(D('40000'), DATE(2027, 3, 1), DATE(2027, 3, 31)), D('25000'))

    def test_a_saved_row_on_a_built_in_day_replaces_it(self):
        StatutoryRule.objects.create(kind='PF_CEILING', effective_from=DATE(2026, 9, 17), value=D('26000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 10, 1)), D('26000'))
        self.assertEqual(pf_ceiling_on(DATE(2026, 9, 16)), D('15000'))

    def test_saved_esi_limit_is_used(self):
        StatutoryRule.objects.create(kind='ESI_LIMIT', effective_from=DATE(2027, 1, 1), value=D('25000'))
        self.assertEqual(esi_limit_on(DATE(2026, 12, 31)), D('21000'))
        self.assertEqual(esi_limit_on(DATE(2027, 1, 1)), D('25000'))

    def test_page_opens_and_saves_and_removes(self):
        self.assertEqual(self.client.get(reverse('statutory_rules')).status_code, 200)
        r = self.client.post(reverse('statutory_rules'), {'act': 'add', 'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': '25,000', 'note': 'test'}, follow=True)
        self.assertContains(r, 'Saved.')
        row = StatutoryRule.objects.get()
        self.assertEqual(row.value, D('25000.00'))
        self.client.post(reverse('statutory_rules'), {'act': 'delete', 'pk': row.pk}, follow=True)
        self.assertEqual(StatutoryRule.objects.count(), 0)

    def test_bad_input_is_refused(self):
        for data in ({'kind': 'ESI_LIMIT', 'effective_from': 'x', 'value': '1'}, {'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': '-5'},
                     {'kind': 'ESI_LIMIT', 'effective_from': '2027-01-01', 'value': 'abc'}, {'kind': 'NOPE', 'effective_from': '2027-01-01', 'value': '5'}):
            self.client.post(reverse('statutory_rules'), dict(data, act='add'), follow=True)
        self.assertEqual(StatutoryRule.objects.count(), 0)

    def test_only_the_company_owner_can_open_it(self):
        self.client.logout()
        self.assertNotEqual(self.client.get(reverse('statutory_rules')).status_code, 200)
