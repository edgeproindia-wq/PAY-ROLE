import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import Employee, PayrollRun, PayrollRunLine
from .models_settlement import FinalSettlement
from .models_statutory2 import EmployeeStatutory
from .salary_history_models import SalaryRevision
from .tests import make_company, make_user, make_employee
from .tests_company_isolation import make_released_run


class Module10Base(TestCase):
    def setUp(self):
        self.company = make_company('Rep10 Co')
        self.owner = make_user('rep10owner', 'COMPANY_OWNER', self.company)
        self.emp = make_employee(self.company, 'R10001')
        self.client.force_login(self.owner)

    def rows(self, key, **params):
        r = self.client.get(reverse('rep_' + key), params)
        self.assertEqual(r.status_code, 200)
        return r


class ReportTests(Module10Base):
    def test_salary_revision_lists_increments_only(self):
        SalaryRevision.objects.filter(employee=self.emp).delete()
        for d, basic in ((datetime.date(2026, 1, 1), 20000), (datetime.date(2026, 6, 1), 22000)):
            SalaryRevision.objects.create(employee=self.emp, effective_from=d, basic=Decimal(basic), note='annual')
        r = self.client.get(reverse('rep_salary_revision'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '2026-06-01')
        self.assertContains(r, '2,000.00')
        self.assertNotContains(r, '2026-01-01')

    def test_salary_revision_export_and_other_company(self):
        other = make_company('Other Rep10')
        oe = make_employee(other, 'O10001', 'o10@example.com')
        SalaryRevision.objects.filter(employee=oe).delete()
        SalaryRevision.objects.create(employee=oe, effective_from=datetime.date(2026, 1, 1), basic=Decimal('100'))
        SalaryRevision.objects.create(employee=oe, effective_from=datetime.date(2026, 2, 1), basic=Decimal('999'))
        r = self.client.get(reverse('rep_salary_revision'), {'export': 'csv'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b'999', r.content)

    def test_pt_and_branch_show_state(self):
        run, line = make_released_run(self.company, self.emp, 'PS10')
        PayrollRunLine.objects.filter(pk=line.pk).update(professional_tax=Decimal('200'))
        EmployeeStatutory.objects.update_or_create(employee=self.emp, defaults={'state': 'Karnataka'})
        r = self.client.get(reverse('rep_pt'), {'run': run.pk})
        self.assertContains(r, 'Karnataka')
        self.assertContains(r, 'State-wise total')
        r = self.client.get(reverse('rep_branch_wise'), {'run': run.pk})
        self.assertContains(r, 'Karnataka')

    def test_branch_falls_back_to_department_without_location(self):
        run, _l = make_released_run(self.company, self.emp, 'PS10')
        r = self.client.get(reverse('rep_branch_wise'), {'run': run.pk})
        self.assertContains(r, 'do not have a branch field yet')

    def test_ff_report_reads_new_settlement(self):
        FinalSettlement.objects.create(company=self.company, employee=self.emp, last_working_day=datetime.date(2026, 8, 31),
                                       total_earnings=Decimal('5000'), total_deductions=Decimal('1000'), net_amount=Decimal('4000'), status='APPROVED')
        r = self.client.get(reverse('rep_ff'))
        self.assertContains(r, 'R10001')
        self.assertContains(r, '4,000.00')
        self.assertContains(r, 'Approved')


class DashboardKpiTests(Module10Base):
    def test_kpis_for_latest_run(self):
        run, line = make_released_run(self.company, self.emp, 'PS10')
        r = self.client.get(reverse('dashboard'))
        k = r.context['kpi10']
        self.assertEqual(k['employees'], 1)
        self.assertEqual(k['gross'], line.total_earnings)
        self.assertEqual(k['net'], line.net_pay)
        self.assertEqual(k['deductions'], line.total_deductions)
        self.assertEqual(k['paid'] + k['unpaid'], k['net'])
        self.assertContains(r, 'id="payrollKpis"')
        self.assertContains(r, 'Employees with Payroll Errors')

    def test_pending_approval_counts_draft_and_validated(self):
        make_released_run(self.company, self.emp, 'PS10')
        PayrollRun.objects.create(company=self.company, month='September 2026', status='VALIDATED')
        k = self.client.get(reverse('dashboard')).context['kpi10']
        self.assertEqual(k['pending_approval'], 1)

    def test_no_card_without_a_run(self):
        r = self.client.get(reverse('dashboard'))
        self.assertNotContains(r, 'id="payrollKpis"')

    def test_errors_count_missing_uan_and_unpaid_people(self):
        run, line = make_released_run(self.company, self.emp, 'PS10')
        PayrollRunLine.objects.filter(pk=line.pk).update(pf=Decimal('1800'))
        k = self.client.get(reverse('dashboard')).context['kpi10']
        self.assertEqual(k['errors'], 1)
        EmployeeStatutory.objects.update_or_create(employee=self.emp, defaults={'uan': '100200300400'})
        k = self.client.get(reverse('dashboard')).context['kpi10']
        self.assertEqual(k['errors'], 0)