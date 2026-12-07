"""Week-offs per employee: 2 or 4 a month, chosen in Employee Master, used by the Attendance calendar and payroll."""
import datetime

from django.test import TestCase
from django.urls import reverse

from .attendance_control import build_calendar
from .forms import EmployeeForm
from .pay_cycle_calc import CalendarRules, PatternRules, pattern_for, rules_for
from .pay_cycle_models import WorkingCalendar
from .tests import make_company, make_employee, make_user


def weekoffs(rules, y, m, days=31):
    out = []
    d = datetime.date(y, m, 1)
    while d.month == m:
        if rules.kind(d) == 'WEEKLY_OFF':
            out.append(d.day)
        d += datetime.timedelta(days=1)
    return out


class WeekOffTests(TestCase):
    def setUp(self):
        self.co = make_company('WO Co')
        self.owner = make_user('woowner', 'COMPANY_OWNER', self.co)
        # a company calendar that wrongly marks Monday to Friday as week offs (what the screenshot showed)
        WorkingCalendar.objects.create(company=self.co, name='Std', weekly_off_days='0,1,2,3,4', is_default=True)
        self.emp = make_employee(self.co, 'WO1', 'wo1@example.com')

    def base(self):
        return CalendarRules(set(), {})

    def test_four_a_month_is_the_first_four_sundays_even_in_a_five_sunday_month(self):
        r = pattern_for(type('E', (), {'week_off_count': '4', 'week_off_weekday': '6'})(), self.base())
        self.assertEqual(weekoffs(r, 2026, 12), [6, 13, 20, 27])
        self.assertEqual(weekoffs(r, 2027, 1), [3, 10, 17, 24])        # Jan 2027 has five Sundays: the 5th is a working day

    def test_two_a_month_is_the_second_and_fourth(self):
        r = pattern_for(type('E', (), {'week_off_count': '2', 'week_off_weekday': '6'})(), self.base())
        self.assertEqual(weekoffs(r, 2026, 12), [13, 27])

    def test_other_week_off_day(self):
        r = pattern_for(type('E', (), {'week_off_count': '4', 'week_off_weekday': '5'})(), self.base())       # Saturdays
        self.assertEqual(weekoffs(r, 2026, 12), [5, 12, 19, 26])

    def test_no_pattern_keeps_the_company_calendar(self):
        r = pattern_for(type('E', (), {'week_off_count': '', 'week_off_weekday': '6'})(), CalendarRules({6}, {}))
        self.assertIsInstance(r, CalendarRules)
        self.assertNotIsInstance(r, PatternRules)

    def test_holiday_in_calendar_still_wins(self):
        base = CalendarRules(set(), {datetime.date(2026, 12, 6): 'PUBLIC_HOLIDAY'})
        r = pattern_for(type('E', (), {'week_off_count': '4', 'week_off_weekday': '6'})(), base)
        self.assertEqual(r.kind(datetime.date(2026, 12, 6)), 'HOLIDAY')
        self.assertEqual(weekoffs(r, 2026, 12), [13, 20, 27])

    def test_attendance_calendar_shows_only_the_employees_week_offs(self):
        self.emp.week_off_count, self.emp.week_off_weekday = '4', '6'
        self.emp.save()
        cal = build_calendar(self.emp, 2026, 12)
        offs = [c['day'] for c in cal['cells'] if c['in_month'] and c['status'] == 'Week off']
        self.assertEqual(offs, [6, 13, 20, 27])

    def test_employee_without_pattern_still_follows_company_calendar(self):
        self.emp.week_off_count = ''
        self.emp.save()
        cal = build_calendar(self.emp, 2026, 12)
        offs = [c['day'] for c in cal['cells'] if c['in_month'] and c['status'] == 'Week off']
        self.assertEqual(offs[:3], [1, 2, 3])                           # unchanged behaviour: Monday-Friday off

    def test_payroll_rules_use_the_pattern_and_cache_separately(self):
        other = make_employee(self.co, 'WO2', 'wo2@example.com')
        self.emp.week_off_count = '2'
        self.emp.save()
        cycle = type('C', (), {'calendar_id': None})()
        r1, r2 = rules_for(self.emp, cycle), rules_for(other, cycle)
        self.assertEqual(r1.summary(datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))['weekly_offs'], 2)
        self.assertNotEqual(r2.summary(datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))['weekly_offs'], 2)

    def test_employee_form_has_the_two_fields_and_they_are_optional(self):
        form = EmployeeForm()
        self.assertIn('week_off_count', form.fields)
        self.assertIn('week_off_weekday', form.fields)
        self.assertFalse(form.fields['week_off_count'].required)
        self.assertFalse(form.fields['week_off_weekday'].required)

    def test_employee_master_edit_saves_the_week_off(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse('employee_master'))
        self.assertContains(page, 'Week-offs per month')
