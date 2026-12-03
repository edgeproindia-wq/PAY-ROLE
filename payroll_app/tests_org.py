from django.test import TestCase
from django.urls import reverse

from .models import Company, Employee, User
from .org_models import Branch, CostCentre, Department, Designation, EmployeeAllocation, FinancialYear, Project

TABS = ['company', 'branches', 'departments', 'designations', 'cost-centres', 'projects', 'financial-years', 'allocation']


def url(tab):
    return reverse('org_' + tab.replace('-', '_'))


class OrgBase(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('oo', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.emp_user = User.objects.create_user('ee', 'e@a.com', 'Zx#Quartz7788', role='EMPLOYEE', company=self.co)
        self.emp = Employee.objects.create(company=self.co, employee_code='E1', first_name='Asha', last_name='K',
                                           date_of_joining='2026-01-01', email='e1@x.com')
        self.client.force_login(self.owner)


class OrgTests(OrgBase):
    def test_every_tab_opens_for_owner(self):
        for t in TABS:
            self.assertEqual(self.client.get(url(t)).status_code, 200, t)

    def test_employee_and_anonymous_blocked(self):
        self.client.force_login(self.emp_user)
        self.assertIn(self.client.get(url('branches')).status_code, (302, 403))
        self.client.logout()
        self.assertEqual(self.client.get(url('branches')).status_code, 302)

    def test_company_profile_saves_and_rejects_duplicate_name(self):
        self.client.post(url('company'), {'name': 'A Renamed', 'contact_email': 'x@a.com', 'address': 'Hosur'})
        self.co.refresh_from_db()
        self.assertEqual((self.co.name, self.co.address), ('A Renamed', 'Hosur'))
        self.client.post(url('company'), {'name': 'b'})
        self.co.refresh_from_db()
        self.assertEqual(self.co.name, 'A Renamed')

    def test_branch_add_edit_toggle_delete_and_single_head_office(self):
        self.client.post(url('branches'), {'action': 'add', 'name': 'Hosur', 'is_head_office': 'on'})
        self.client.post(url('branches'), {'action': 'add', 'name': 'Hubli', 'is_head_office': 'on'})
        self.assertEqual(Branch.objects.filter(company=self.co, is_head_office=True).count(), 1)
        b = Branch.objects.get(name='Hubli')
        self.assertTrue(b.is_head_office)
        self.client.post(url('branches'), {'action': 'edit', 'pk': b.pk, 'name': 'Hubli 2', 'city': 'Hubli'})
        b.refresh_from_db()
        self.assertEqual((b.name, b.city), ('Hubli 2', 'Hubli'))
        self.client.post(url('branches'), {'action': 'toggle', 'pk': b.pk})
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        self.client.post(url('branches'), {'action': 'delete', 'pk': b.pk})
        self.assertFalse(Branch.objects.filter(pk=b.pk).exists())

    def test_duplicate_name_is_rejected_without_error_page(self):
        self.client.post(url('departments'), {'action': 'add', 'name': 'HR'})
        r = self.client.post(url('departments'), {'action': 'add', 'name': 'HR'}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Department.objects.filter(company=self.co).count(), 1)

    def test_in_use_items_cannot_be_deleted(self):
        d = Department.objects.create(company=self.co, name='Eng')
        Designation.objects.create(company=self.co, name='Detailer', department=d)
        self.client.post(url('departments'), {'action': 'delete', 'pk': d.pk})
        self.assertTrue(Department.objects.filter(pk=d.pk).exists())

    def test_cost_centre_project_and_financial_year(self):
        self.client.post(url('cost-centres'), {'action': 'add', 'code': 'CC1', 'name': 'Detailing'})
        cc = CostCentre.objects.get(code='CC1')
        self.client.post(url('projects'), {'action': 'add', 'code': 'P1', 'name': 'MSI', 'cost_centre': cc.pk, 'status': 'ACTIVE'})
        self.assertEqual(Project.objects.get(code='P1').cost_centre, cc)
        self.client.post(url('projects'), {'action': 'add', 'code': 'P2', 'name': 'Bad', 'status': 'ACTIVE',
                                           'start_date': '2026-05-01', 'end_date': '2026-04-01'})
        self.assertFalse(Project.objects.filter(code='P2').exists())
        self.client.post(url('financial-years'), {'action': 'add', 'label': '2026-27', 'start_date': '2026-04-01', 'end_date': '2027-03-31', 'is_current': 'on'})
        self.client.post(url('financial-years'), {'action': 'add', 'label': '2027-28', 'start_date': '2027-04-01', 'end_date': '2028-03-31', 'is_current': 'on'})
        self.assertEqual(FinancialYear.objects.filter(company=self.co, is_current=True).get().label, '2027-28')
        self.client.post(url('financial-years'), {'action': 'add', 'label': '2030-31', 'start_date': '2031-04-01', 'end_date': '2031-03-31'})
        self.assertFalse(FinancialYear.objects.filter(label='2030-31').exists())

    def test_employee_allocation(self):
        b = Branch.objects.create(company=self.co, name='Hosur')
        self.client.post(url('allocation'), {'employee': self.emp.pk, 'branch': b.pk})
        self.assertEqual(EmployeeAllocation.objects.get(employee=self.emp).branch, b)

    def test_other_company_data_is_invisible_and_untouchable(self):
        ob = Branch.objects.create(company=self.other, name='Secret')
        self.assertNotContains(self.client.get(url('branches')), 'Secret')
        self.client.post(url('branches'), {'action': 'delete', 'pk': ob.pk})
        self.client.post(url('branches'), {'action': 'edit', 'pk': ob.pk, 'name': 'Hacked'})
        ob.refresh_from_db()
        self.assertEqual(ob.name, 'Secret')
        d = Department.objects.create(company=self.co, name='Mine')
        self.client.post(url('departments'), {'action': 'add', 'name': 'X', 'branch': ob.pk})
        self.assertFalse(Department.objects.filter(name='X').exists())
        self.assertEqual(d.company, self.co)

    def test_sidebar_links_present(self):
        r = self.client.get(url('company'))
        for t in ('branches', 'departments', 'financial-years', 'allocation'):
            self.assertContains(r, url(t))
