import datetime

from django.test import TestCase
from django.urls import reverse

from .attendance_control import build_calendar
from .attendance_models import AttendanceLock
from .models import Attendance, Employee, LeaveRequest
from .tests_audit import company, employee, user

DAY = datetime.date(2026, 11, 8)      # a Sunday in the past
WORK = datetime.date(2026, 11, 10)    # a Tuesday in the past


def cell(emp, day):
    cal = build_calendar(emp, day.year, day.month)
    return next(c for c in cal['cells'] if c['in_month'] and c['date'] == day)


class CalendarDisplayTests(TestCase):
    def setUp(self):
        self.c = company('Calco')
        self.e = employee(self.c, 'CL1', 'cl1@ex.com')

    def test_pattern_week_off_has_no_label(self):
        for d in range(1, 31):
            c = cell(self.e, datetime.date(2026, 11, d))
            if c['auto_off']:
                self.assertEqual(c['status'], '')

    def test_no_punch_past_working_day_reads_not_marked(self):
        self.assertEqual(cell(self.e, WORK)['status'], 'Not marked')

    def test_before_joining_stays_blank(self):
        self.e.date_of_joining = datetime.date(2026, 11, 20)
        self.e.save()
        self.assertEqual(cell(self.e, WORK)['status'], '')

    def test_marked_week_off_shows_and_is_not_counted_as_leave(self):
        Attendance.objects.create(employee=self.e, date=WORK, status='LEAVE', remarks='WEEK OFF')
        before = build_calendar(self.e, 2026, 11)['summary']['leave']
        c = cell(self.e, WORK)
        self.assertEqual((c['status'], c['css']), ('Week off', 'weekoff'))
        Attendance.objects.filter(employee=self.e, date=WORK).delete()
        self.assertEqual(build_calendar(self.e, 2026, 11)['summary']['leave'], before)     # no record now: Not marked, not leave
        self.assertEqual(cell(self.e, WORK)['status'], 'Not marked')


class MarkDayTests(TestCase):
    def setUp(self):
        self.c = company('Markco')
        self.owner = user('mkown', 'COMPANY_OWNER', self.c)
        self.e = employee(self.c, 'MK1', 'mk1@ex.com', login='mkemp')
        self.url = reverse('attendance_mark_day')
        self.client.force_login(self.owner)

    def post(self, kind, day=WORK, **kw):
        data = {'employee': self.e.pk, 'date': day.isoformat(), 'kind': kind}
        data.update(kw)
        return self.client.post(self.url, data)

    def rec(self, day=WORK):
        return Attendance.objects.filter(employee=self.e, date=day).first()

    def test_mark_week_off(self):
        self.assertEqual(self.post('WEEKOFF').status_code, 302)
        r = self.rec()
        self.assertEqual((r.status, r.remarks), ('LEAVE', 'WEEK OFF'))
        self.assertEqual(cell(self.e, WORK)['status'], 'Week off')

    def test_mark_absent_then_clear(self):
        self.post('ABSENT')
        self.assertEqual(self.rec().status, 'ABSENT')
        self.post('CLEAR')
        self.assertIsNone(self.rec())

    def test_week_off_can_be_changed_to_absent_and_cleared(self):
        self.post('WEEKOFF')
        self.post('ABSENT')
        self.assertEqual(self.rec().status, 'ABSENT')
        self.post('WEEKOFF')
        self.post('CLEAR')
        self.assertIsNone(self.rec())

    def test_clear_keeps_a_real_present_record(self):
        Attendance.objects.create(employee=self.e, date=WORK, status='PRESENT')
        self.post('CLEAR')
        self.assertEqual(self.rec().status, 'PRESENT')

    def test_refuses_a_day_with_punch(self):
        Attendance.objects.create(employee=self.e, date=WORK, status='PRESENT', check_in=datetime.time(9, 0))
        self.post('ABSENT')
        self.assertEqual(self.rec().status, 'PRESENT')

    def test_refuses_before_joining(self):
        self.e.date_of_joining = datetime.date(2026, 11, 20)
        self.e.save()
        self.post('WEEKOFF')
        self.assertIsNone(self.rec())

    def test_refuses_locked_month(self):
        AttendanceLock.objects.create(company=self.c, year=2026, month=11)
        self.post('WEEKOFF')
        self.assertIsNone(self.rec())

    def test_refuses_approved_leave_day(self):
        LeaveRequest.objects.create(employee=self.e, leave_type='CL', from_date=WORK, to_date=WORK, status='APPROVED')
        self.post('WEEKOFF')
        self.assertIsNone(self.rec())

    def test_other_company_employee_is_refused(self):
        c2 = company('Other')
        e2 = employee(c2, 'OT1', 'ot1@ex.com')
        self.client.post(self.url, {'employee': e2.pk, 'date': WORK.isoformat(), 'kind': 'ABSENT'})
        self.assertFalse(Attendance.objects.filter(employee=e2).exists())

    def test_employee_role_cannot_mark(self):
        self.client.force_login(self.e.user)
        self.post('ABSENT')
        self.assertIsNone(self.rec())

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_bad_input_changes_nothing(self):
        self.post('NONSENSE')
        self.client.post(self.url, {'employee': self.e.pk, 'date': 'x', 'kind': 'ABSENT'})
        self.assertFalse(Attendance.objects.filter(employee=self.e).exists())

    def test_open_redirect_is_blocked(self):
        r = self.post('WEEKOFF', back='https://evil.example/x')
        self.assertNotIn('evil.example', r['Location'])
        r = self.post('CLEAR', back='/attendance/')
        self.assertEqual(r['Location'], '/attendance/')

    def test_buttons_shown_to_owner_only(self):
        r = self.client.get(reverse('attendance'), {'employee': self.e.pk})
        self.assertContains(r, 'id="markDayForm"')
        self.client.force_login(self.e.user)
        self.assertNotContains(self.client.get(reverse('attendance')), 'id="markDayForm"')
