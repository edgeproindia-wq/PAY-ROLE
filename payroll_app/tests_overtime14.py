import datetime
from decimal import Decimal as D

from django.urls import reverse

from .attendance_models import AttendancePolicy
from .models import PayrollRun
from .models_overtime import OvertimeClaim
from .models_phase4 import Shift, ShiftAssignment
from .payroll_engine import build_run_lines
from .tests_attendance_control import Base, MON, T
from .tests_audit import user


class OvertimeApprovalTests(Base):
    def setUp(self):
        super().setUp()
        sh = Shift.objects.create(company=self.c1, name='Day', start_time=T(9), end_time=T(18), break_minutes=60, grace_minutes=10)
        ShiftAssignment.objects.create(company=self.c1, employee=self.e1, shift=sh, effective_from=datetime.date(2026, 1, 1))
        self.att(MON, check_in=T(9), check_out=T(20))              # 10 working hours, shift is 8: 2 hours overtime
        p = AttendancePolicy.objects.get_or_create(company=self.c1)[0]
        p.ot_enabled = True
        p.save()
        self.url = reverse('ot_approval') + '?month=2026-09'

    def work_out(self):
        return self.client.post(reverse('ot_approval'), {'action': 'calculate', 'month': '2026-09'})

    def payroll(self):
        run = PayrollRun.objects.create(company=self.c1, month='September 2026', status='DRAFT')
        build_run_lines(run, [self.e1])
        return run, run.lines.get(employee=self.e1)

    def test_overtime_is_worked_out_from_attendance_and_the_shift(self):
        self.work_out()
        c = OvertimeClaim.objects.get(employee=self.e1)
        self.assertEqual((c.hours, c.rate, c.amount, c.status), (D('2.00'), D('208.33'), D('416.67'), 'PENDING'))   # 50,000 / 30 / 8 x 2 hours

    def test_nothing_is_paid_before_approval(self):
        self.work_out()
        _run, line = self.payroll()
        self.assertEqual(line.other_earnings, D('0.00'))

    def test_approved_overtime_is_paid_once_and_shown_as_its_own_line(self):
        self.work_out()
        c = OvertimeClaim.objects.get()
        self.client.post(reverse('ot_approval'), {'action': 'approve', 'claim': c.pk, 'month': '2026-09'})
        c.refresh_from_db()
        self.assertEqual((c.status, c.decided_by), ('APPROVED', self.owner))
        run, line = self.payroll()
        self.assertEqual(line.other_earnings, D('416.67'))
        self.assertIn(('Overtime allowance', D('416.67')), [(d.label, d.amount) for d in line.details.all()])
        build_run_lines(run, [self.e1])                           # reprocessing the draft must not lose or double it
        self.assertEqual(run.lines.get(employee=self.e1).other_earnings, D('416.67'))
        run2 = PayrollRun.objects.create(company=self.c1, month='September 2026 (2)', status='DRAFT')
        c.refresh_from_db()
        self.assertEqual(c.paid_in_run_id, run.pk)

    def test_rejected_overtime_is_not_paid(self):
        self.work_out()
        c = OvertimeClaim.objects.get()
        self.client.post(reverse('ot_approval'), {'action': 'reject', 'claim': c.pk, 'month': '2026-09'})
        self.assertEqual(self.payroll()[1].other_earnings, D('0.00'))

    def test_approve_all_waiting(self):
        self.work_out()
        self.client.post(reverse('ot_approval'), {'action': 'approve', 'month': '2026-09'})
        self.assertEqual(OvertimeClaim.objects.get().status, 'APPROVED')

    def test_decided_claims_are_not_changed_by_working_out_again(self):
        self.work_out()
        self.client.post(reverse('ot_approval'), {'action': 'approve', 'month': '2026-09'})
        self.work_out()
        self.assertEqual(OvertimeClaim.objects.get().status, 'APPROVED')

    def test_another_company_cannot_decide_it(self):
        self.work_out()
        c = OvertimeClaim.objects.get()
        self.client.force_login(self.owner2)
        self.client.post(reverse('ot_approval'), {'action': 'approve', 'claim': c.pk, 'month': '2026-09'})
        c.refresh_from_db()
        self.assertEqual(c.status, 'PENDING')

    def test_an_employee_cannot_open_the_page(self):
        self.client.force_login(self.e1.user)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)

    def test_page_opens_and_lists_the_claim(self):
        self.work_out()
        r = self.client.get(self.url)
        self.assertContains(r, 'A1')
        self.assertContains(r, '416.67')

    def test_approval_setting_is_saved_on_the_rules_page(self):
        data = {'standard_start': '09:30', 'standard_end': '18:30', 'break_minutes': '60', 'late_grace_minutes': '10', 'early_grace_minutes': '10',
                'ot_min_minutes': '30', 'ot_multiplier': '1.5', 'ot_hours_per_day': '8', 'ot_cap_hours': '0', 'ot_enabled': 'on'}
        self.client.post(reverse('ac_policy'), data)
        self.assertFalse(AttendancePolicy.objects.get(company=self.c1).ot_approval_required)
        self.client.post(reverse('ac_policy'), dict(data, ot_approval_required='on'))
        self.assertTrue(AttendancePolicy.objects.get(company=self.c1).ot_approval_required)

    def test_overtime_is_taxable_pay(self):
        from .attendance_control import attendance_earnings
        self.work_out()
        self.client.post(reverse('ot_approval'), {'action': 'approve', 'month': '2026-09'})
        run = PayrollRun.objects.create(company=self.c1, month='September 2026', status='DRAFT')
        amount, taxable = attendance_earnings(self.e1, run, (datetime.date(2026, 9, 1), datetime.date(2026, 9, 30)), D('50000'), 30)
        self.assertEqual((amount, taxable), (D('416.67'), D('416.67')))