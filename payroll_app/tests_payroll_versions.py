"""Approved payroll cannot be changed silently: versions, reopen with a reason, audit entry, frozen figures."""
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import AuditLog, Employee, PayrollRun, PayrollRunLine, SalaryStructure
from .tests import make_company, make_employee, make_user


class PayrollVersionTests(TestCase):
    def setUp(self):
        self.co = make_company('Version Co')
        self.owner = make_user('verowner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'VR1', 'vr1@example.com')
        SalaryStructure.objects.create(employee=self.emp, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        self.client.force_login(self.owner)

    def post(self, **data):
        return self.client.post(reverse('payroll_combined'), data, follow=True)

    def approved_run(self):
        self.post(action='create', month='September 2026')
        run = PayrollRun.objects.get(company=self.co)
        for a in ('validate', 'approve'):
            self.post(action=a, run_id=run.pk)
        run.refresh_from_db()
        return run

    def test_approving_stores_version_one_with_the_figures(self):
        run = self.approved_run()
        v = run.versions.get()
        self.assertEqual((v.number, v.kind, v.employees), (1, 'APPROVED', 1))
        self.assertEqual(v.total_net, run.lines.get().net_pay)

    def test_approved_run_cannot_be_reprocessed_or_rejected(self):
        run = self.approved_run()
        net = run.lines.get().net_pay
        self.post(action='reprocess', run_id=run.pk)
        self.post(action='reject', run_id=run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, 'APPROVED')
        self.assertEqual(run.lines.get().net_pay, net)

    def test_reopen_needs_a_reason_and_keeps_the_approved_version_and_audit(self):
        run = self.approved_run()
        self.post(action='reopen', run_id=run.pk, reason='')
        run.refresh_from_db()
        self.assertEqual(run.status, 'APPROVED')
        self.post(action='reopen', run_id=run.pk, reason='Wrong LOP for one employee')
        run.refresh_from_db()
        self.assertEqual(run.status, 'DRAFT')
        v = run.versions.get(kind='REOPENED')
        self.assertEqual((v.number, v.reason), (2, 'Wrong LOP for one employee'))
        self.assertTrue(AuditLog.objects.filter(details__icontains='reopened').exists())

    def test_payroll_admin_cannot_reopen(self):
        run = self.approved_run()
        pa = make_user('verpa', 'PAYROLL_ADMIN', self.co)
        self.client.force_login(pa)
        self.post(action='reopen', run_id=run.pk, reason='I want to change it')
        run.refresh_from_db()
        self.assertEqual(run.status, 'APPROVED')

    def test_released_run_cannot_be_reopened(self):
        run = self.approved_run()
        self.post(action='release', run_id=run.pk)
        self.post(action='reopen', run_id=run.pk, reason='Too late to change')
        run.refresh_from_db()
        self.assertEqual(run.status, 'RELEASED')

    def test_correction_after_reopen_is_a_new_version_with_the_change_listed(self):
        run = self.approved_run()
        self.post(action='reopen', run_id=run.pk, reason='Basic was entered wrong')
        SalaryStructure.objects.filter(employee=self.emp).update(basic=30000, special_allowance=0)
        self.post(action='reprocess', run_id=run.pk)
        for a in ('validate', 'approve'):
            self.post(action=a, run_id=run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, 'APPROVED')
        self.assertEqual([v.kind for v in run.versions.order_by('number')], ['APPROVED', 'REOPENED', 'APPROVED'])
        page = self.client.get(reverse('payroll_run_detail', args=[run.pk]))
        self.assertContains(page, 'Version history')
        self.assertContains(page, 'Basic was entered wrong')
        self.assertContains(page, 'VR1')

    def test_saving_changed_figures_on_an_approved_line_is_refused(self):
        run = self.approved_run()
        line = run.lines.get()
        line.net_pay = line.net_pay + 1
        with self.assertRaises(ValidationError):
            line.save()
        line.refresh_from_db()
        line.payment_status = 'SUCCESS'                     # payment details are not salary figures
        line.save()

    def test_draft_line_can_still_be_saved(self):
        self.post(action='create', month='October 2026')
        run = PayrollRun.objects.get(company=self.co, month='October 2026')
        line = run.lines.get()
        line.net_pay = line.net_pay + 1
        line.save()
