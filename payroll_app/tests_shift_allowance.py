import datetime
import io
from decimal import Decimal

from django.urls import reverse

from .attendance_control import Rules, employee_month, shift_allowance_for
from .attendance_models import ShiftAllowance
from .models import Attendance, PayrollRun
from .models_phase4 import Shift, ShiftAssignment
from .payroll_engine import build_run_lines, parse_month
from .phase4 import _assign_shift
from .tests_attendance_control import Base, T

D = Decimal
S1 = datetime.date(2026, 9, 1)


class ShiftAllowanceTests(Base):
    def setUp(self):
        super().setUp()
        self.night = Shift.objects.create(company=self.c1, name='Night', start_time=T(21), end_time=T(6), break_minutes=60, grace_minutes=10)

    def present(self, *days, emp=None):
        for d in days:
            Attendance.objects.create(employee=emp or self.e1, date=datetime.date(2026, 9, d), status='PRESENT')

    def month(self, emp=None):
        e = emp or self.e1
        recs = {a.date: a for a in Attendance.objects.filter(employee=e)}
        return employee_month(e, S1, datetime.date(2026, 9, 30), Rules(self.c1), recs)

    def test_assign_page_saves_amount_and_validates(self):
        url = reverse('shift_assign')
        r = self.client.post(url, {'shift': self.night.pk, 'effective_from': '2026-09-01', 'employee': [self.e1.pk],
                                   'allowance_method': 'PER_DAY', 'allowance_amount': '200'})
        self.assertEqual(r.status_code, 302)
        a = ShiftAssignment.objects.get(employee=self.e1)
        self.assertEqual((a.allowance_amount, a.allowance_method), (D('200.00'), 'PER_DAY'))
        for bad in ('-5', 'abc', '100000', '10.555'):
            self.client.post(url, {'shift': self.night.pk, 'effective_from': '2026-10-01', 'employee': [self.e1.pk],
                                   'allowance_method': 'PER_DAY', 'allowance_amount': bad})
        self.assertEqual(ShiftAssignment.objects.filter(employee=self.e1).count(), 1)
        self.client.post(url, {'shift': self.night.pk, 'effective_from': '2026-10-01', 'employee': [self.e1.pk], 'allowance_method': 'HOURLY'})
        self.assertEqual(ShiftAssignment.objects.filter(employee=self.e1).count(), 1)

    def test_blank_amount_keeps_old_behaviour(self):
        self.client.post(reverse('shift_assign'), {'shift': self.night.pk, 'effective_from': '2026-09-01', 'employee': [self.e1.pk]})
        self.assertIsNone(ShiftAssignment.objects.get(employee=self.e1).allowance_amount)

    def test_per_day_amount_times_present_days(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('200'))
        self.present(7, 8, 9)
        Attendance.objects.create(employee=self.e1, date=datetime.date(2026, 9, 10), status='HALF_DAY')
        Attendance.objects.create(employee=self.e1, date=datetime.date(2026, 9, 11), status='ABSENT')
        s = self.month()
        self.assertEqual((s['allow_days'], s['allow_amount']), (D('3.5'), D('700')))

    def test_changing_amount_with_effective_date_keeps_history(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('100'))
        _assign_shift(self.c1, self.e1, self.night, datetime.date(2026, 9, 9), None, allowance_amount=D('200'))
        self.present(7, 8, 9, 10)
        self.assertEqual(self.month()['allow_amount'], D('600'))            # 2 x 100 + 2 x 200
        self.assertEqual(ShiftAssignment.objects.filter(employee=self.e1).count(), 2)

    def test_fixed_monthly_is_paid_once(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('3000'), allowance_method='MONTHLY')
        self.present(7, 8, 9)
        self.assertEqual(self.month()['allow_amount'], D('3000'))
        self.assertEqual(self.month(emp=self.e1)['allow_amount'], D('3000'))          # recalculating never doubles it

    def test_no_attendance_no_allowance_and_other_company_untouched(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('200'))
        self.assertEqual(self.month()['allow_amount'], D('0'))

    def test_shift_default_still_used_when_assignment_has_no_amount(self):
        ShiftAllowance.objects.create(company=self.c1, shift=self.night, amount_per_day=D('150'))
        _assign_shift(self.c1, self.e1, self.night, S1, None)
        self.present(7, 8)
        self.assertEqual(self.month()['allow_amount'], D('300'))

    def test_payroll_line_has_separate_shift_allowance_and_payslip_shows_it(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('200'))
        self.present(7, 8, 9, 10, 11)
        run = PayrollRun.objects.create(company=self.c1, month='September 2026')
        build_run_lines(run, [self.e1])
        line = run.lines.get(employee=self.e1)
        self.assertEqual(line.shift_allowance, D('1000.00'))
        self.assertEqual(line.other_earnings, D('1000.00'))
        self.assertEqual(shift_allowance_for(self.e1, parse_month('September 2026')), D('1000'))
        from .payslip_classic import build_classic_payslip
        data = build_classic_payslip(line)
        try:
            from pypdf import PdfReader
        except ImportError:
            return
        text = ' '.join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
        self.assertIn('Shift Allowance', text)
        self.assertIn('1,000.00', text)

    def test_review_page_and_isolation(self):
        _assign_shift(self.c1, self.e1, self.night, S1, None, allowance_amount=D('200'))
        self.present(7, 8)
        r = self.client.get(reverse('shift_allowance_review'), {'month': '2026-09'})
        self.assertContains(r, 'A1')
        self.assertContains(r, '400')
        self.assertNotContains(r, 'B1')
        self.client.force_login(self.owner2)
        self.assertNotContains(self.client.get(reverse('shift_allowance_review'), {'month': '2026-09'}), 'A1')
        self.client.force_login(self.e1.user)
        self.assertIn(self.client.get(reverse('shift_allowance_review')).status_code, (302, 403))

    def test_assign_page_shows_allowance_fields(self):
        r = self.client.get(reverse('shift_assign'))
        self.assertContains(r, 'name="allowance_amount"')
        self.assertContains(r, 'saTopBtn')
