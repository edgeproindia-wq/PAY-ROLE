import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .models import Attendance, SalaryStructure
from .models_statutory2 import EmployeeStatutory, MinimumWage
from .statutory_phase2 import attendance_report, bonus_rows, minimum_for, minwage_rows
from .tests import make_company, make_employee, make_user

DATE = datetime.date


class ZoneAndAttendanceTests(TestCase):
    def setUp(self):
        self.co = make_company('Zone Co')
        self.client.force_login(make_user('zoneowner', 'COMPANY_OWNER', self.co))
        self.emp = make_employee(self.co, 'ZE1', 'ze1@example.com')
        SalaryStructure.objects.create(employee=self.emp, basic=9000, hra=3000, conveyance=1000, special_allowance=5000)

    def test_zone_row_wins_over_all_zone_row(self):
        MinimumWage.objects.create(company=self.co, state='Karnataka', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('15000'))
        MinimumWage.objects.create(company=self.co, state='Karnataka', zone='Zone A', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('20000'))
        self.assertEqual(minimum_for(self.co, 'Karnataka', 'SKILLED', DATE(2026, 12, 1), 'Zone A').monthly_amount, D('20000'))
        self.assertEqual(minimum_for(self.co, 'Karnataka', 'SKILLED', DATE(2026, 12, 1), 'Zone B').monthly_amount, D('15000'))
        self.assertEqual(minimum_for(self.co, 'Karnataka', 'SKILLED', DATE(2026, 12, 1)).monthly_amount, D('15000'))

    def test_check_uses_the_employee_zone(self):
        EmployeeStatutory.objects.create(employee=self.emp, state='Karnataka', skill_category='SKILLED', zone='Zone A')
        MinimumWage.objects.create(company=self.co, state='Karnataka', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('15000'))
        MinimumWage.objects.create(company=self.co, state='Karnataka', zone='Zone A', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('20000'))
        row = minwage_rows(self.co, DATE(2026, 12, 1))[0]
        self.assertEqual((row['zone'], row['minimum'], row['status']), ('Zone A', D('20000'), 'Below minimum wage'))
        self.assertContains(self.client.get(reverse('stat_minwage')), 'Zone A')

    def test_zone_is_saved_from_both_pages(self):
        self.client.post(reverse('stat_profiles'), {f'zone_{self.emp.pk}': 'Zone C', f'cat_{self.emp.pk}': 'SKILLED'})
        self.assertEqual(EmployeeStatutory.objects.get(employee=self.emp).zone, 'Zone C')
        self.client.post(reverse('stat_state_rates'), {'act': 'mw', 'state': 'Kerala', 'zone': 'Zone C', 'category': 'SKILLED', 'effective_from': '2026-01-01', 'monthly_amount': '18000'})
        self.assertEqual(MinimumWage.objects.get().zone, 'Zone C')
        self.assertContains(self.client.get(reverse('stat_state_rates')), 'Zone C')

    def test_bonus_uses_zone_minimum_wage(self):
        EmployeeStatutory.objects.create(employee=self.emp, state='Karnataka', skill_category='SKILLED', zone='Zone A')
        MinimumWage.objects.create(company=self.co, state='Karnataka', zone='Zone A', category='SKILLED', effective_from=DATE(2026, 1, 1), monthly_amount=D('8500'))
        self.assertEqual(bonus_rows(self.co, 2026, D('8.33'))[0][0]['wage'], D('8500'))

    def test_attendance_register_monthly_and_quarterly(self):
        for d, s in ((1, 'PRESENT'), (2, 'PRESENT'), (3, 'ABSENT'), (4, 'LEAVE'), (5, 'HALF_DAY')):
            Attendance.objects.create(employee=self.emp, date=DATE(2026, 10, d), status=s)
        headers, rows, _ = attendance_report(self.co, [DATE(2026, 10, 1)])
        self.assertEqual(len(headers), 9 + 31)
        r = rows[0]
        self.assertEqual((r[2], r[3], r[4]), (D('2.5'), 1, 1))
        self.assertEqual(r[9:14], ['P', 'P', 'A', 'L', 'H'])
        page = self.client.get(reverse('stat_reports') + '?report=attendance&period=month&month=2026-10')
        self.assertContains(page, 'Attendance register')
        csv_text = self.client.get(reverse('stat_reports') + '?report=attendance&period=quarter&month=2026-10&csv=1').content.decode()
        self.assertIn('Overtime hours', csv_text)
        self.assertEqual(self.client.get(reverse('stat_reports') + '?report=attendance&period=year&month=2026-10').status_code, 200)
