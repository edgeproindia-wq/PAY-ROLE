"""Daily Attendance Report: rows, counts, Excel, PDF, isolation, access."""
import datetime
import io

from django.test import TestCase
from django.urls import reverse

from .attendance_daily import build_day, parse_day
from .models import Attendance
from .tests import make_company, make_employee, make_user

T = datetime.time
DAY = datetime.date(2026, 10, 1)


class DailyTests(TestCase):
    def setUp(self):
        self.co = make_company('Daily Co')
        self.other = make_company('Other Daily Co')
        self.owner = make_user('day_owner', 'COMPANY_OWNER', self.co)
        self.e1 = make_employee(self.co, 'D1', 'd1@r.test')
        self.e2 = make_employee(self.co, 'D2', 'd2@r.test')
        self.f = make_employee(self.other, 'DF', 'df@r.test')
        Attendance.objects.create(employee=self.e1, date=DAY, status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))
        Attendance.objects.create(employee=self.f, date=DAY, status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))
        self.client.force_login(self.owner)

    def test_rows_and_counts(self):
        rows, counts = build_day(self.co, DAY)
        by = {r['code']: r for r in rows}
        self.assertEqual(set(by), {'D1', 'D2'})
        self.assertEqual(by['D1']['status'], 'Present')
        self.assertEqual(by['D1']['cin'], '09:00')
        self.assertEqual(by['D2']['status'], 'Not marked')
        self.assertEqual(counts['P'], 1)

    def test_page_excel_pdf(self):
        r = self.client.get(reverse('attendance_daily'), {'day': '2026-10-01'})
        self.assertContains(r, '<td>D1</td>')
        self.assertNotContains(r, '<td>DF</td>')
        x = self.client.get(reverse('attendance_daily'), {'day': '2026-10-01', 'export': 'xlsx'})
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(x.content)).active
        self.assertEqual((ws['A6'].value, ws['B6'].value), ('01 Oct 2026', 'D1'))
        p = self.client.get(reverse('attendance_daily'), {'day': '2026-10-01', 'export': 'pdf'})
        self.assertTrue(p.content.startswith(b'%PDF'))

    def test_bad_day_falls_back(self):
        self.assertIsInstance(parse_day('banana'), datetime.date)

    def test_not_for_employee(self):
        emp = make_user('day_emp', 'EMPLOYEE', self.co)
        self.client.force_login(emp)
        self.assertNotEqual(self.client.get(reverse('attendance_daily')).status_code, 200)
