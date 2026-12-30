import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .attendance_control import Rules, day_facts, month_locked
from .attendance_models import (AttendanceLock, AttendancePolicy, AttendanceRequest, LeaveEncashment, LeavePolicy,
                                ShiftAllowance)
from .leave import leave_balance
from .models import Attendance, LeaveRequest, PayrollRun, SalaryStructure
from .models_phase4 import Shift, ShiftAssignment
from .tests_audit import company, employee, user

T = datetime.time
D = Decimal
MON = datetime.date(2026, 9, 7)      # a Monday
SUN = datetime.date(2026, 9, 6)


class Base(TestCase):
    def setUp(self):
        self.c1, self.c2 = company('Acme'), company('Beta')
        self.owner = user('own', 'COMPANY_OWNER', self.c1)
        self.owner2 = user('own2', 'COMPANY_OWNER', self.c2)
        self.e1 = employee(self.c1, 'A1', 'a1@ex.com', login='emp1')
        self.b1 = employee(self.c2, 'B1', 'b1@ex.com')
        for e in (self.e1, self.b1):
            SalaryStructure.objects.create(employee=e, basic=30000, hra=12000, conveyance=1600, special_allowance=6400)
        self.client.force_login(self.owner)

    def att(self, day=MON, **kw):
        kw.setdefault('status', 'PRESENT')
        return Attendance.objects.create(employee=self.e1, date=day, **kw)


class FactsTests(Base):
    def test_late_early_missing_wfh_and_calendar(self):
        rules = Rules(self.c1)                                   # standard 09:30-18:30, grace 10
        f = day_facts(self.e1, self.att(check_in=T(10, 0), check_out=T(17, 0)), MON, rules, today=datetime.date(2026, 9, 30))
        self.assertTrue(f['late'] and f['early'] and not f['missing'])
        f = day_facts(self.e1, Attendance(employee=self.e1, date=MON, status='PRESENT', check_in=T(9, 30)), MON, rules, today=datetime.date(2026, 9, 30))
        self.assertTrue(f['missing'])
        f = day_facts(self.e1, Attendance(employee=self.e1, date=MON, status='PRESENT', check_in=T(9, 30), remarks='WFH: home'), MON, rules, today=datetime.date(2026, 9, 30))
        self.assertTrue(f['wfh'])
        self.assertEqual(day_facts(self.e1, None, SUN, rules)['kind'], 'WEEKLY_OFF')
        self.assertEqual(day_facts(self.e1, None, SUN, rules)['label'], 'Weekly off')

    def test_overtime_minutes_follow_shift(self):
        sh = Shift.objects.create(company=self.c1, name='Day', start_time=T(9), end_time=T(18), break_minutes=60, grace_minutes=10)
        ShiftAssignment.objects.create(company=self.c1, employee=self.e1, shift=sh, effective_from=datetime.date(2026, 1, 1))
        f = day_facts(self.e1, self.att(check_in=T(9, 0), check_out=T(19, 30)), MON, Rules(self.c1))
        self.assertEqual(f['ot'], 90)

    def test_pages_open(self):
        for n in ('ac_daily', 'ac_monthly', 'ac_requests', 'ac_lock', 'ac_policy', 'ac_leave_policy', 'ac_encash'):
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        self.client.force_login(self.e1.user)
        self.assertIn(self.client.get(reverse('ac_daily')).status_code, (302, 403))
        self.assertEqual(self.client.get(reverse('my_requests')).status_code, 200)

    def test_other_company_not_listed(self):
        r = self.client.get(reverse('ac_monthly'), {'month': '2026-09'})
        self.assertContains(r, 'A1')
        self.assertNotContains(r, 'B1 Emp')


class RequestAndLockTests(Base):
    def test_employee_request_and_owner_approval(self):
        self.client.force_login(self.e1.user)
        self.client.post(reverse('my_requests'), {'kind': 'MISSING_PUNCH', 'date': '2026-09-07', 'check_in': '09:30', 'check_out': '18:30', 'reason': 'Forgot'})
        req = AttendanceRequest.objects.get()
        self.assertEqual(req.status, 'PENDING')
        self.client.post(reverse('my_requests'), {'kind': 'MISSING_PUNCH', 'date': '2026-09-07', 'reason': 'again'})
        self.assertEqual(AttendanceRequest.objects.count(), 1)             # no duplicate pending
        self.client.post(reverse('ac_requests'), {'pk': req.pk, 'action': 'approve'})   # employee cannot approve
        self.assertEqual(AttendanceRequest.objects.get().status, 'PENDING')
        self.client.force_login(self.owner)
        self.client.post(reverse('ac_requests'), {'pk': req.pk, 'action': 'approve', 'comment': 'ok'})
        a = Attendance.objects.get(employee=self.e1, date=MON)
        self.assertEqual((a.status, a.check_in, a.check_out), ('PRESENT', T(9, 30), T(18, 30)))

    def test_wfh_marks_present_with_tag(self):
        r = AttendanceRequest.objects.create(company=self.c1, employee=self.e1, kind='WFH', date=MON, reason='Home')
        self.client.post(reverse('ac_requests'), {'pk': r.pk, 'action': 'approve'})
        self.assertTrue(Attendance.objects.get(employee=self.e1).remarks.startswith('WFH'))

    def test_other_company_cannot_decide(self):
        r = AttendanceRequest.objects.create(company=self.c1, employee=self.e1, kind='WFH', date=MON, reason='x')
        self.client.force_login(self.owner2)
        self.client.post(reverse('ac_requests'), {'pk': r.pk, 'action': 'approve'})
        self.assertEqual(AttendanceRequest.objects.get().status, 'PENDING')

    def test_lock_blocks_every_path(self):
        self.client.post(reverse('ac_lock'), {'month': '2026-09', 'action': 'lock'})
        self.assertTrue(month_locked(self.c1, MON))
        self.assertFalse(month_locked(self.c2, MON))
        # attendance form
        self.client.post(reverse('attendance'), {'employee': self.e1.pk, 'date': '2026-09-07', 'status': 'PRESENT'})
        self.assertEqual(Attendance.objects.count(), 0)
        # bulk
        self.client.post(reverse('attendance_bulk'), {'date': '2026-09-07', 'action': 'present_all'})
        self.assertEqual(Attendance.objects.count(), 0)
        # approved request
        r = AttendanceRequest.objects.create(company=self.c1, employee=self.e1, kind='WFH', date=MON, reason='x')
        self.client.post(reverse('ac_requests'), {'pk': r.pk, 'action': 'approve'})
        self.assertEqual(AttendanceRequest.objects.get().status, 'PENDING')
        # employee cannot raise a request for a locked month
        self.client.force_login(self.e1.user)
        self.client.post(reverse('my_requests'), {'kind': 'WFH', 'date': '2026-09-08', 'reason': 'y'})
        self.assertEqual(AttendanceRequest.objects.count(), 1)
        # unlock
        self.client.force_login(self.owner)
        self.client.post(reverse('ac_lock'), {'month': '2026-09', 'action': 'unlock'})
        self.assertFalse(AttendanceLock.objects.exists())


class LeavePolicyTests(Base):
    def test_monthly_accrual_and_carry_forward(self):
        LeavePolicy.objects.create(company=self.c1, leave_type='CASUAL', annual_days=12, accrual='MONTHLY', carry_forward_max=5)
        LeaveRequest.objects.create(employee=self.e1, leave_type='CASUAL', from_date=datetime.date(2025, 3, 3), to_date=datetime.date(2025, 3, 4), status='APPROVED')
        bal = leave_balance(self.e1, 2025)
        self.assertEqual(bal['CASUAL']['entitled'], D('17'))                   # past year: all 12 + 5 carried from 2024
        self.assertEqual(bal['CASUAL']['remaining'], D('15'))                  # 2 days taken
        b26 = leave_balance(self.e1, 2026)['CASUAL']
        self.assertEqual(b26['carried'], D('5'))                               # 10 left, capped at 5
        self.assertGreaterEqual(b26['entitled'], D('5'))

    def test_no_policy_keeps_defaults(self):
        self.assertEqual(leave_balance(self.e1, 2026)['CASUAL']['entitled'], 12)

    def test_policy_page_saves(self):
        self.client.post(reverse('ac_leave_policy'), {'leave_type': 'EARNED', 'annual_days': '18', 'accrual': 'MONTHLY', 'encashable': 'on', 'max_encash_days': '6'})
        p = LeavePolicy.objects.get(company=self.c1)
        self.assertEqual((p.annual_days, p.accrual, p.encashable, p.max_encash_days), (D('18.0'), 'MONTHLY', True, D('6.0')))


class EncashAndPayrollTests(Base):
    def setUp(self):
        super().setUp()
        LeavePolicy.objects.create(company=self.c1, leave_type='EARNED', annual_days=15, encashable=True, max_encash_days=6)

    def run_payroll(self, month='September 2026'):
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': month})
        return PayrollRun.objects.get(company=self.c1, month__iexact=month)

    def test_encashment_rules_and_paid_once(self):
        self.client.post(reverse('ac_encash'), {'action': 'create', 'employee': self.e1.pk, 'leave_type': 'EARNED', 'days': '7'})
        self.assertEqual(LeaveEncashment.objects.count(), 0)                    # over the 6-day limit
        self.client.post(reverse('ac_encash'), {'action': 'create', 'employee': self.e1.pk, 'leave_type': 'CASUAL', 'days': '2'})
        self.assertEqual(LeaveEncashment.objects.count(), 0)                    # not encashable
        self.client.post(reverse('ac_encash'), {'action': 'create', 'employee': self.e1.pk, 'leave_type': 'EARNED', 'days': '4'})
        enc = LeaveEncashment.objects.get()
        self.assertEqual(enc.amount, D('4000.00'))                              # 4 x 30000/30
        self.client.post(reverse('ac_encash'), {'pk': enc.pk, 'action': 'approve'})
        run = self.run_payroll()
        line = run.lines.get(employee=self.e1)
        self.assertEqual(line.other_earnings, D('4000.00'))
        enc.refresh_from_db()
        self.assertEqual((enc.status, enc.paid_in_run_id), ('PAID', run.pk))
        self.assertEqual(leave_balance(self.e1, datetime.date.today().year)['EARNED']['remaining'], D('11'))
        run2 = self.run_payroll('October 2026')
        self.assertEqual(run2.lines.get(employee=self.e1).other_earnings, D('0.00'))      # never twice

    def test_overtime_and_shift_allowance_in_payroll(self):
        sh = Shift.objects.create(company=self.c1, name='Night', start_time=T(9), end_time=T(18), break_minutes=60, grace_minutes=10)
        ShiftAssignment.objects.create(company=self.c1, employee=self.e1, shift=sh, effective_from=datetime.date(2026, 1, 1))
        ShiftAllowance.objects.create(company=self.c1, shift=sh, amount_per_day=100)
        self.att(MON, check_in=T(9), check_out=T(20))                            # 11h - 1h break = 10h; 2h overtime
        self.att(datetime.date(2026, 9, 8), check_in=T(9), check_out=T(18))
        run = self.run_payroll()
        self.assertEqual(run.lines.get(employee=self.e1).other_earnings, D('200.00'))     # shift allowance only: overtime is off
        run.lines.all().delete()
        run.delete()
        p = AttendancePolicy.objects.get(company=self.c1)
        p.ot_enabled = True
        p.ot_approval_required = False                        # direct payment, no approval step
        p.save()
        run = self.run_payroll()
        gross = D('50000')
        ot = (gross / 30 / D('8')) * 2
        self.assertEqual(run.lines.get(employee=self.e1).other_earnings, (D('200') + ot).quantize(D('0.01')))

    def test_nothing_changes_without_setup(self):
        self.att(MON, check_in=T(9), check_out=T(20))
        run = self.run_payroll()
        self.assertEqual(run.lines.get(employee=self.e1).other_earnings, D('0.00'))


class CalendarTests(Base):
    def test_calendar_cells_and_statuses(self):
        from .attendance_control import build_calendar
        self.att(MON, check_in=T(10, 0), check_out=T(18, 30))
        self.att(datetime.date(2026, 9, 8), status='ABSENT')
        self.att(datetime.date(2026, 9, 9), status='HALF_DAY', check_in=T(9, 30), check_out=T(13, 30))
        LeaveRequest.objects.create(employee=self.e1, leave_type='CASUAL', from_date=datetime.date(2026, 9, 10), to_date=datetime.date(2026, 9, 10), status='APPROVED')
        data = build_calendar(self.e1, 2026, 9)
        by = {c['date']: c for c in data['cells']}
        self.assertEqual(by[MON]['status'], 'Present')
        self.assertTrue(by[MON]['late'])
        self.assertEqual(by[datetime.date(2026, 9, 8)]['status'], 'Absent')
        self.assertEqual(by[datetime.date(2026, 9, 10)]['status'], 'Leave (CL)')
        self.assertEqual(by[SUN]['status'], '')
        self.assertTrue(by[SUN]['auto_off'])
        self.assertEqual(data['summary']['present'], D('1.5'))
        # only the approved CL is leave; a past working day with no punch and no record shows Absent, never Leave
        unmarked = len([c for c in data['cells'] if c['in_month'] and c['status'] == 'Absent' and c['date'] != datetime.date(2026, 9, 8)])
        self.assertEqual(data['summary']['absent'], D('1.5') + unmarked)
        self.assertEqual(data['summary']['leave'], D('1'))
        self.assertTrue(unmarked > 0)
        self.assertTrue(all(len(w) == 7 for w in data['weeks']))

    def test_pages(self):
        r = self.client.get(reverse('ac_calendar'), {'month': '2026-09'})
        self.assertContains(r, 'September 2026')
        self.assertContains(r, 'Average attendance')
        self.client.force_login(self.e1.user)
        self.assertContains(self.client.get(reverse('my_calendar'), {'month': '2026-09'}), 'My Attendance Calendar')
        self.assertIn(self.client.get(reverse('ac_calendar')).status_code, (302, 403))

    def test_owner_cannot_pick_other_company_employee(self):
        r = self.client.get(reverse('ac_calendar'), {'employee': self.b1.pk, 'month': '2026-09'})
        self.assertNotContains(r, 'B1 Emp')


class AttendancePageCalendarTests(Base):
    """The main Attendance page opens as a calendar, with the records table below it."""
    def test_owner_page_has_calendar_and_table(self):
        self.att(MON, check_in=T(9, 0), check_out=T(18, 0))
        r = self.client.get(reverse('attendance'), {'month': '2026-09'})
        self.assertContains(r, 'September 2026')
        self.assertContains(r, 'Average attendance')
        self.assertContains(r, 'All attendance records')
        self.assertContains(r, 'attTable')
        self.assertNotContains(r, 'attChart')

    def test_owner_does_not_see_other_company_employee(self):
        r = self.client.get(reverse('attendance'), {'employee': self.b1.pk})
        self.assertNotContains(r, 'B1 Emp')

    def test_employee_sees_own_calendar(self):
        self.client.force_login(self.e1.user)
        r = self.client.get(reverse('attendance'), {'month': '2026-09'})
        self.assertContains(r, 'Average attendance')
        self.assertContains(r, 'Check In')
