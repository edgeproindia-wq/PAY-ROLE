import datetime
from django.test import TestCase
from django.urls import reverse
from .tests import make_company, make_employee, make_user


class MonthPickerTests(TestCase):
    def test_owner_sees_month_dropdown_and_can_open_november(self):
        co = make_company('Pick Co')
        owner = make_user('pick_owner', 'COMPANY_OWNER', co)
        make_employee(co, 'P1', 'p1@r.test')
        self.client.force_login(owner)
        r = self.client.get(reverse('attendance'), {'month': '2026-11'})
        self.assertContains(r, 'calMonthPick')
        self.assertContains(r, 'value="2026-11"')
        self.assertContains(r, 'November 2026')
