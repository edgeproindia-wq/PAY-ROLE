import datetime

from .attendance_control import Rules, day_facts, employee_month
from .models import Attendance
from .tests_attendance_control import Base, T, MON


class MinutesTests(Base):
    def test_late_and_early_minutes(self):
        rules = Rules(self.c1)                       # standard 09:30-18:30, grace 10
        a = self.att(check_in=T(10, 0), check_out=T(17, 0))
        f = day_facts(self.e1, a, MON, rules, today=datetime.date(2026, 9, 30))
        self.assertEqual((f['late_min'], f['early_min']), (30, 90))

    def test_within_grace_is_zero(self):
        f = day_facts(self.e1, self.att(check_in=T(9, 38), check_out=T(18, 25)), MON, Rules(self.c1), today=datetime.date(2026, 9, 30))
        self.assertEqual((f['late'], f['early'], f['late_min'], f['early_min']), (False, False, 0, 0))

    def test_month_totals_and_pages(self):
        a = self.att(check_in=T(10, 0), check_out=T(17, 0))
        s = employee_month(self.e1, datetime.date(2026, 9, 1), datetime.date(2026, 9, 30), Rules(self.c1), {MON: a})
        self.assertEqual((s['late'], s['late_min'], s['early_min']), (1, 30, 90))
        from django.urls import reverse
        r = self.client.get(reverse('ac_monthly'), {'month': '2026-09'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '30')
        r = self.client.get(reverse('ac_daily'), {'date': '2026-09-07'})
        self.assertContains(r, 'min')
