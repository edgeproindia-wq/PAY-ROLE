"""New and existing employees get 4 week-offs on Sunday by default, whatever the company calendar says."""
import datetime

from django.test import TestCase

from .attendance_control import build_calendar
from .models import Employee
from .pay_cycle_models import WorkingCalendar
from .tests import make_company, make_employee


class WeekOffDefaultTests(TestCase):
    def setUp(self):
        self.co = make_company('Default WO Co')
        WorkingCalendar.objects.create(company=self.co, name='Std', weekly_off_days='0,1,2,3,4', is_default=True)

    def offs(self, emp):
        cal = build_calendar(emp, 2026, 12)
        return [c['day'] for c in cal['cells'] if c['in_month'] and c['status'] == 'Week off']

    def test_new_employee_defaults_to_four_sundays(self):
        emp = make_employee(self.co, 'DW1', 'dw1@example.com')
        self.assertEqual((emp.week_off_count, emp.week_off_weekday), ('4', '6'))
        self.assertEqual(self.offs(emp), [6, 13, 20, 27])

    def test_old_blank_rows_are_filled_by_the_migration_function(self):
        import importlib
        from django.apps import apps
        emp = make_employee(self.co, 'DW2', 'dw2@example.com')
        Employee.objects.filter(pk=emp.pk).update(week_off_count='', week_off_weekday='')
        mod = importlib.import_module('payroll_app.migrations.0037_week_off_default_four')
        mod.set_defaults(apps, None)
        emp.refresh_from_db()
        self.assertEqual((emp.week_off_count, emp.week_off_weekday), ('4', '6'))

    def test_two_a_month_can_still_be_chosen(self):
        emp = make_employee(self.co, 'DW3', 'dw3@example.com')
        emp.week_off_count = '2'
        emp.save()
        self.assertEqual(self.offs(emp), [13, 27])
