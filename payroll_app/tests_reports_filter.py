"""Reports: Branch / Department / Status filter on the employee-based reports."""
import csv
import io
from decimal import Decimal

from .org_models import Branch, EmployeeAllocation
from .tests_reports import RepBase, line, emp


class ReportPeopleFilterTests(RepBase):
    def setUp(self):
        super().setUp()
        self.hub = Branch.objects.create(company=self.co, name='Hubli')
        self.hos = Branch.objects.create(company=self.co, name='Hosur')
        EmployeeAllocation.objects.create(employee=self.e1, branch=self.hub)
        EmployeeAllocation.objects.create(employee=self.e2, branch=self.hos)
        self.url = '/reports/monthly-register/'

    def codes(self, r):
        return [row[0][0] for row in r.context['table']]

    def test_no_filter_shows_everyone(self):
        r = self.client.get(self.url, {'run': self.sep.pk})
        self.assertEqual(sorted(self.codes(r)), ['E1', 'E2', 'E3'])
        self.assertIsNotNone(r.context['people_filter'])

    def test_branch_filter(self):
        r = self.client.get(self.url, {'run': self.sep.pk, 'branch': self.hub.pk})
        self.assertEqual(self.codes(r), ['E1'])

    def test_department_filter_and_totals(self):
        r = self.client.get(self.url, {'run': self.sep.pk, 'dept': 'Engineering'})
        self.assertEqual(sorted(self.codes(r)), ['E1', 'E3'])
        net_idx = [c[0] for c in r.context['cols']].index('Net pay')
        self.assertEqual(r.context['totals'][net_idx][0], '43,350.00')

    def test_status_filter(self):
        self.e3.employment_status = 'RESIGNED'
        self.e3.save()
        r = self.client.get(self.url, {'run': self.sep.pk, 'status': 'RESIGNED'})
        self.assertEqual(self.codes(r), ['E3'])
        r = self.client.get(self.url, {'run': self.sep.pk, 'status': 'ACTIVE'})
        self.assertEqual(sorted(self.codes(r)), ['E1', 'E2'])

    def test_combined_filters(self):
        r = self.client.get(self.url, {'run': self.sep.pk, 'dept': 'Engineering', 'branch': self.hub.pk})
        self.assertEqual(self.codes(r), ['E1'])

    def test_export_respects_filter(self):
        r = self.client.get(self.url, {'run': self.sep.pk, 'dept': 'Admin', 'export': 'csv'})
        rows = list(csv.reader(io.StringIO(r.content.decode())))
        self.assertEqual([x[0] for x in rows[1:-1]], ['E2'])

    def test_other_company_branch_is_ignored(self):
        ob = Branch.objects.create(company=self.other, name='Elsewhere')
        r = self.client.get(self.url, {'run': self.sep.pk, 'branch': ob.pk})
        self.assertEqual(self.codes(r), [])

    def test_reports_without_employee_rows_have_no_filter_bar(self):
        r = self.client.get('/reports/department-wise/', {'run': self.sep.pk})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['people_filter'])

    def test_every_report_still_opens_with_filters(self):
        from .reports import REPORTS
        for key, spec in REPORTS.items():
            r = self.client.get('/reports/%s/' % key, {'run': self.sep.pk, 'dept': 'Engineering', 'status': 'ACTIVE'})
            self.assertEqual(r.status_code, 200, key)
