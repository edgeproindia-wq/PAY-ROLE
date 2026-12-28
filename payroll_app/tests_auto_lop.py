import datetime
import zoneinfo
from decimal import Decimal

from .auto_lop import auto_lop_days
from .biometric_models import BiometricPunch
from .models import Attendance, LeaveRequest
from .tests_phase5 import Base

IST = zoneinfo.ZoneInfo('Asia/Kolkata')
SEP = datetime.date(2026, 9, 1)
END = datetime.date(2026, 9, 30)


def punch(company, emp, uid, day, hh=9):
    BiometricPunch.objects.create(company=company, device_user_id=uid, employee=emp,
                                  punched_at=datetime.datetime.combine(day, datetime.time(hh), tzinfo=IST))


class AutoLopTests(Base):
    def days(self):
        d = SEP
        while d <= END:
            yield d
            d += datetime.timedelta(days=1)

    def setup_month(self, machine_down=()):
        for d in self.days():
            if d not in machine_down:
                punch(self.c1, self.e2, 'A2', d)               # colleague punches every day: the machine was working
            if d.weekday() != 6 and d not in (datetime.date(2026, 9, 8), datetime.date(2026, 9, 9), datetime.date(2026, 9, 10)):
                Attendance.objects.create(employee=self.e1, date=d, status='PRESENT')
        punch(self.c1, self.e1, 'A1', SEP)                      # e1 uses the machine
        LeaveRequest.objects.create(employee=self.e1, leave_type='CASUAL', from_date=datetime.date(2026, 9, 10),
                                    to_date=datetime.date(2026, 9, 10), status='APPROVED')

    def test_unmarked_working_days_are_lop_but_not_leave_or_offs(self):
        self.setup_month()
        self.assertEqual(auto_lop_days(self.e1, SEP, END), Decimal('2'))      # 8 and 9 Sep: no record, no leave; 10 Sep is approved leave

    def test_a_day_the_machine_was_down_is_not_lop(self):
        self.setup_month(machine_down=(datetime.date(2026, 9, 9),))
        self.assertEqual(auto_lop_days(self.e1, SEP, END), Decimal('1'))

    def test_staff_who_never_use_the_machine_are_untouched(self):
        self.setup_month()
        self.assertEqual(auto_lop_days(self.joiner('M9', datetime.date(2020, 1, 1)), SEP, END), Decimal('0'))

    def test_payroll_line_gets_the_lop_and_deduction(self):
        self.setup_month()
        line = self.make_run('September 2026').lines.get(employee=self.e1)
        self.assertEqual(line.lop_days, Decimal('2.0'))
        self.assertEqual(line.lop_amount, Decimal('2666.67'))

    def test_company_without_biometric_is_unchanged(self):
        line = self.make_run('September 2026').lines.get(employee=self.e1)
        self.assertEqual(line.lop_days, Decimal('0'))
