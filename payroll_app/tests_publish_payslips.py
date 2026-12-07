"""Release keeps payslips hidden from employees until Publish; the 9-step tracker follows the run."""
from django.test import TestCase
from django.urls import reverse

from .models import Employee, Notification, PayrollRun, SalaryStructure
from .tests import make_company, make_employee, make_user


class PublishPayslipTests(TestCase):
    def setUp(self):
        self.co = make_company('Publish Co')
        self.owner = make_user('pubowner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'PB1', 'pb1@example.com')
        self.user = make_user('pubemp', 'EMPLOYEE', self.co)
        Employee.objects.filter(pk=self.emp.pk).update(user=self.user)
        SalaryStructure.objects.create(employee=self.emp, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)

    def post(self, **data):
        self.client.force_login(self.owner)
        return self.client.post(reverse('payroll_combined'), data, follow=True)

    def released_run(self):
        self.post(action='create', month='September 2026')
        run = PayrollRun.objects.get(company=self.co)
        for a in ('validate', 'approve', 'release'):
            self.post(action=a, run_id=run.pk)
        run.refresh_from_db()
        return run

    def employee_sees(self, run):
        self.client.force_login(self.user)
        line = run.lines.get()
        return (self.client.get(reverse('payslip_detail', args=[line.pk])).status_code == 200,
                self.client.get(reverse('payslips')).context['lines'].count())

    def test_release_holds_payslips_until_publish(self):
        run = self.released_run()
        self.assertEqual(run.status, 'RELEASED')
        self.assertFalse(run.payslips_published)
        self.assertEqual(self.employee_sees(run), (False, 0))
        self.assertFalse(Notification.objects.filter(recipient=self.user).exists())

    def test_publish_makes_them_visible_and_notifies(self):
        run = self.released_run()
        self.post(action='publish', run_id=run.pk)
        run.refresh_from_db()
        self.assertTrue(run.payslips_published)
        self.assertIsNotNone(run.published_at)
        self.assertEqual(self.employee_sees(run), (True, 1))
        self.assertEqual(Notification.objects.filter(recipient=self.user).count(), 1)

    def test_publish_twice_notifies_once_and_hide_works(self):
        run = self.released_run()
        self.post(action='publish', run_id=run.pk)
        self.post(action='publish', run_id=run.pk)
        self.assertEqual(Notification.objects.filter(recipient=self.user).count(), 1)
        self.post(action='unpublish', run_id=run.pk)
        run.refresh_from_db()
        self.assertFalse(run.payslips_published)
        self.assertEqual(self.employee_sees(run), (False, 0))

    def test_owner_still_sees_released_payslip_before_publish(self):
        run = self.released_run()
        self.client.force_login(self.owner)
        line = run.lines.get()
        self.assertEqual(self.client.get(reverse('payslip_detail', args=[line.pk])).status_code, 200)

    def test_cannot_publish_a_run_that_is_not_released(self):
        self.post(action='create', month='September 2026')
        run = PayrollRun.objects.get(company=self.co)
        self.post(action='publish', run_id=run.pk)
        run.refresh_from_db()
        self.assertIsNone(run.published_at)

    def test_old_released_runs_stay_visible_to_employees(self):
        run = PayrollRun.objects.create(company=self.co, month='August 2026', status='RELEASED')     # default: published
        from .models import PayrollRunLine
        PayrollRunLine.objects.create(payroll_run=run, employee=self.emp, basic=1, gross_salary=1, net_pay=1)
        self.assertEqual(self.employee_sees(run)[1], 1)

    def test_tracker_shows_next_step(self):
        self.post(action='create', month='September 2026')
        page = self.client.get(reverse('payroll_combined'))
        self.assertContains(page, 'id="runTracker"')
        self.assertContains(page, 'Next: step 6, HR verification')
        run = PayrollRun.objects.get(company=self.co)
        for a in ('validate', 'approve', 'release'):
            self.post(action=a, run_id=run.pk)
        page = self.client.get(reverse('payroll_combined'))
        self.assertContains(page, 'Publish payslips')
        self.assertContains(page, 'Next: step 8, Salary disbursement')
        self.post(action='publish', run_id=run.pk)
        self.assertContains(self.client.get(reverse('payroll_combined')), 'Payslips published')
