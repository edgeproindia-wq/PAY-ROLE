"""Attendance Report: counts, Excel, PDF, department filter, isolation, access, audit trail and the button on the Attendance page."""
import datetime
import io

from django.test import TestCase
from django.urls import reverse

from .attendance_report import build_detail, build_report, parse_month
from .models import Attendance, AuditLog
from .tests import make_company, make_employee, make_user

T = datetime.time
OCT = '2026-10'


class ReportBase(TestCase):
    def setUp(self):
        self.co = make_company('Report Co')
        self.other = make_company('Other Report Co')
        self.owner = make_user('rep_owner', 'COMPANY_OWNER', self.co)
        self.e1 = make_employee(self.co, 'R1', 'r1@r.test')
        self.e2 = make_employee(self.co, 'R2', 'r2@r.test')
        self.e1.department, self.e2.department = 'Detailing', 'Admin'
        self.e1.save()
        self.e2.save()
        self.foreign = make_employee(self.other, 'F1', 'f1@r.test')
        self.client.force_login(self.owner)
        d = lambda n: datetime.date(2026, 10, n)
        Attendance.objects.create(employee=self.e1, date=d(1), status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))
        Attendance.objects.create(employee=self.e1, date=d(2), status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))
        Attendance.objects.create(employee=self.e1, date=d(5), status='HALF_DAY', check_in=T(9, 0), check_out=T(13, 0))
        Attendance.objects.create(employee=self.e1, date=d(6), status='ABSENT')
        Attendance.objects.create(employee=self.e1, date=d(7), status='LEAVE')
        Attendance.objects.create(employee=self.foreign, date=d(1), status='PRESENT', check_in=T(9, 0), check_out=T(18, 0))

    def row(self, code='R1', **kw):
        days, rows, totals = build_report(self.co, *parse_month(OCT), **kw)
        return days, {r['code']: r for r in rows}, totals


class CountTests(ReportBase):
    def test_counts_for_the_month(self):
        days, rows, _t = self.row()
        r = rows['R1']
        self.assertEqual((r['present'], r['half'], r['absent'], r['leave']), (2, 1, 1, 1))
        self.assertEqual(len(days), 31)
        self.assertEqual(len(r['days']), 31)
        self.assertEqual(r['days'][0], 'P')
        self.assertEqual(r['days'][4], 'HD')
        self.assertEqual(r['days'][5], 'A')
        self.assertEqual(r['days'][6], 'L')
        self.assertEqual(r['days'][3], 'WO')                      # 4 Oct 2026 is a Sunday
        self.assertEqual(r['week_off'], 4)
        self.assertEqual(r['not_marked'], 22)                     # no punch and no record: Not marked, never leave
        self.assertEqual(str(r['hours']), '20.00')                # 8 h + 8 h + a 4 h half day

    def test_other_company_is_not_in_the_report(self):
        _d, rows, _t = self.row()
        self.assertNotIn('F1', rows)
        self.assertEqual(set(rows), {'R1', 'R2'})

    def test_department_filter(self):
        _d, rows, _t = self.row(dept='Admin')
        self.assertEqual(set(rows), {'R2'})

    def test_search_filter(self):
        _d, rows, _t = self.row(q='r1')
        self.assertEqual(set(rows), {'R1'})

    def test_employee_not_yet_joined_is_blank_before_joining(self):
        self.e2.date_of_joining = datetime.date(2026, 10, 20)
        self.e2.save()
        _d, rows, _t = self.row()
        self.assertEqual(rows['R2']['days'][:19], [''] * 19)

    def test_bad_month_falls_back_to_this_month(self):
        first, last = parse_month('banana')
        self.assertEqual(first.day, 1)
        self.assertGreaterEqual(last, first)


class PageAndExportTests(ReportBase):
    def test_page_shows_rows(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Attendance Report')
        self.assertContains(r, 'R1')
        self.assertNotContains(r, 'F1<')

    def test_excel_has_two_sheets_and_the_numbers(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])
        self.assertIn('Attendance_Report_2026_10.xlsx', r['Content-Disposition'])
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(r.content))
        self.assertEqual(wb.sheetnames, ['Summary', 'Daily'])
        summary = [[c.value for c in row] for row in wb['Summary'].iter_rows(min_row=5)]
        self.assertEqual(summary[0][:6], ['Code', 'Employee', 'Department', 'Present', 'Half day', 'Absent'])
        r1 = next(x for x in summary if x[0] == 'R1')
        self.assertEqual(r1[3:8], [2, 1, 1, 1, 4])
        self.assertEqual(summary[-1][0], 'Total')
        daily = [[c.value for c in row] for row in wb['Daily'].iter_rows(min_row=5)]
        d1 = next(x for x in daily if x[0] == 'R1')
        self.assertEqual(d1[3:10], ['P', 'P', '-', 'WO', 'HD', 'A', 'L'])
        self.assertEqual(d1[3], 'P')
        self.assertEqual(d1[6], 'WO')

    def test_pdf_download(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'pdf'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertIn('Attendance_Report_2026_10.pdf', r['Content-Disposition'])

    def test_pdf_with_no_employees_still_opens(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'pdf', 'dept': 'Nothing'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_formula_text_is_made_safe_in_excel(self):
        self.e1.first_name = '=HYPERLINK("x")'
        self.e1.save()
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'xlsx'})
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(r.content))['Summary']
        names = [row[1].value for row in ws.iter_rows(min_row=6)]
        self.assertTrue(any(n and n.startswith("'=") for n in names))

    def test_names_with_markup_do_not_break_the_pdf(self):
        self.e1.first_name = '<b>Bold & <i>Co'
        self.e1.save()
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'pdf'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_export_is_written_to_the_audit_trail(self):
        self.client.get(reverse('attendance_report'), {'month': OCT, 'export': 'xlsx'})
        self.assertTrue(AuditLog.objects.filter(action='EXPORT', details__contains='Attendance report exported').exists())


class AccessTests(ReportBase):
    def test_employee_cannot_open(self):
        emp_user = make_user('rep_emp', 'EMPLOYEE', self.co)
        self.client.force_login(emp_user)
        for params in ({}, {'export': 'xlsx'}, {'export': 'pdf'}):
            self.assertNotEqual(self.client.get(reverse('attendance_report'), params).status_code, 200)

    def test_not_logged_in_is_sent_to_login(self):
        self.client.logout()
        r = self.client.get(reverse('attendance_report'))
        self.assertEqual(r.status_code, 302)

    def test_other_company_owner_sees_only_own_people(self):
        other_owner = make_user('rep_owner2', 'COMPANY_OWNER', self.other)
        self.client.force_login(other_owner)
        r = self.client.get(reverse('attendance_report'), {'month': OCT})
        self.assertContains(r, 'F1')
        self.assertNotContains(r, 'R1')


class ButtonTests(ReportBase):
    def test_attendance_page_has_the_report_button_for_owner(self):
        r = self.client.get(reverse('attendance'))
        self.assertContains(r, reverse('attendance_report'))
        self.assertContains(r, 'attReportTop')

    def test_button_is_only_in_the_owner_part_of_the_template(self):
        from django.template.loader import get_template
        src = get_template('Attendance.html').template.source
        i = src.index('attReportTop')
        self.assertIn("request.user.role == 'COMPANY_OWNER'", src[max(0, i - 120):i])


class OneEmployeeTests(ReportBase):
    def setUp(self):
        super().setUp()
        Attendance.objects.create(employee=self.e1, date=datetime.date(2026, 10, 8), status='PRESENT', check_in=T(10, 45), check_out=T(18, 0))

    def test_report_for_one_employee_only(self):
        _d, rows, _t = self.row(emp_id=self.e1.pk)
        self.assertEqual(set(rows), {'R1'})

    def test_daily_rows_have_times_hours_and_late_note(self):
        rows, summary = build_detail(self.co, self.e1, *parse_month(OCT))
        self.assertEqual(len(rows), 31)
        by = {r['date'].day: r for r in rows}
        self.assertEqual((by[1]['status'], by[1]['cin'], by[1]['cout'], by[1]['hours']), ('Present', '09:00', '18:00', '8.00'))
        self.assertEqual(by[6]['status'], 'Absent')
        self.assertEqual(by[7]['status'], 'On leave')
        self.assertEqual(by[4]['status'], 'Weekly off')
        self.assertEqual(by[3]['status'], 'Not marked')
        self.assertIn('Late', by[8]['note'])
        self.assertEqual(summary['present'], 3)

    def test_page_for_one_employee(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.e1.pk})
        self.assertContains(r, '09:00')
        self.assertContains(r, 'Not marked')
        self.assertContains(r, 'Check in')
        self.assertNotContains(r, '<td>R2</td>')
        self.assertNotContains(r, '<td style="">R2</td>')

    def test_other_company_employee_is_ignored(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.foreign.pk})
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'F1')
        self.assertContains(r, 'R1')
        for fmt in ('xlsx', 'pdf'):
            self.assertIn('Attendance_Report_2026_10', self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.foreign.pk, 'export': fmt})['Content-Disposition'])

    def test_employee_excel(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.e1.pk, 'export': 'xlsx'})
        self.assertIn('Attendance_R1_2026_10.xlsx', r['Content-Disposition'])
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(r.content))['Employee']
        rows = [[c.value for c in row] for row in ws.iter_rows()]
        self.assertTrue(any(x[:1] == ['Date'] for x in rows))
        first = next(x for x in rows if x[2] == 'Present')
        self.assertEqual((first[3], first[4], first[5]), ('09:00', '18:00', 8.0))
        self.assertTrue(any(x[2] == 'Not marked' for x in rows))

    def test_employee_pdf_and_audit(self):
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.e1.pk, 'export': 'pdf'})
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertIn('Attendance_R1_2026_10.pdf', r['Content-Disposition'])
        self.assertTrue(AuditLog.objects.filter(action='EXPORT', details__contains='employee R1').exists())

    def test_employee_names_with_markup_do_not_break_the_pdf(self):
        self.e1.first_name = '<b>Bold & <i>Co'
        self.e1.save()
        r = self.client.get(reverse('attendance_report'), {'month': OCT, 'emp': self.e1.pk, 'export': 'pdf'})
        self.assertTrue(r.content.startswith(b'%PDF'))
