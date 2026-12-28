import unittest
from django.test import TestCase
from django.urls import reverse

from .branch_tools import DEFAULT_BRANCHES
from .models import Attendance
from .org_models import Branch, EmployeeAllocation
from .tests import make_company, make_employee, make_user

try:
    from . import attendance_list  # noqa: F401
    HAS_LIST = True
except ImportError:
    HAS_LIST = False


class BranchToolsTests(TestCase):
    def setUp(self):
        self.co = make_company('Bt Co')
        self.other = make_company('Other Bt Co')
        self.owner = make_user('bt_owner', 'COMPANY_OWNER', self.co)
        self.a = make_employee(self.co, 'BT001', 'bt1@x.test')
        self.b = make_employee(self.co, 'BT002', 'bt2@x.test')
        self.f = make_employee(self.other, 'BTX01', 'btx@x.test')
        self.client.force_login(self.owner)

    def test_create_defaults_then_bulk_assign_keeps_other_fields(self):
        self.client.post(reverse('branch_assign'), {'action': 'create_defaults'})
        self.assertEqual(sorted(Branch.objects.filter(company=self.co).values_list('name', flat=True)), sorted(DEFAULT_BRANCHES))
        hub = Branch.objects.get(company=self.co, name='Hubli')
        EmployeeAllocation.objects.create(employee=self.a, project=None)
        self.client.post(reverse('branch_assign'), {'action': 'assign', 'branch': hub.pk, 'emp': [self.a.pk, self.b.pk]})
        self.assertEqual(EmployeeAllocation.objects.get(employee=self.a).branch, hub)
        self.assertEqual(EmployeeAllocation.objects.get(employee=self.b).branch, hub)
        self.client.post(reverse('branch_assign'), {'action': 'assign', 'branch': 'clear', 'emp': [self.b.pk]})
        self.assertIsNone(EmployeeAllocation.objects.get(employee=self.b).branch)

    def test_no_cross_company_assignment(self):
        mine = Branch.objects.create(company=self.co, name='Mine')
        theirs = Branch.objects.create(company=self.other, name='Theirs')
        self.client.post(reverse('branch_assign'), {'action': 'assign', 'branch': mine.pk, 'emp': [self.f.pk]})
        self.assertFalse(EmployeeAllocation.objects.filter(employee=self.f).exists())
        self.client.post(reverse('branch_assign'), {'action': 'assign', 'branch': theirs.pk, 'emp': [self.a.pk]})
        self.assertFalse(EmployeeAllocation.objects.filter(employee=self.a, branch=theirs).exists())

    def test_page_lists_only_own_employees_and_blocks_employees(self):
        r = self.client.get(reverse('branch_assign'))
        self.assertEqual(sorted(x['e'].employee_code for x in r.context['rows']), ['BT001', 'BT002'])
        emp_user = make_user('bt_emp', 'EMPLOYEE', self.co)
        self.client.force_login(emp_user)
        self.assertNotEqual(self.client.get(reverse('branch_assign')).status_code, 200)

    @unittest.skipUnless(HAS_LIST, 'smart attendance list not installed')
    def test_attendance_list_filters_by_branch(self):
        import datetime
        br = Branch.objects.create(company=self.co, name='Hosur')
        EmployeeAllocation.objects.create(employee=self.a, branch=br)
        for e in (self.a, self.b):
            Attendance.objects.create(employee=e, date=datetime.date(2026, 9, 1), status='PRESENT')
        codes = lambda r: sorted(x.employee.employee_code for x in r.context['records'])
        self.assertEqual(codes(self.client.get(reverse('attendance'), {'branch': br.pk})), ['BT001'])
        self.assertEqual(codes(self.client.get(reverse('attendance'), {'branch': 'none'})), ['BT002'])
        self.assertEqual(codes(self.client.get(reverse('attendance'))), ['BT001', 'BT002'])
