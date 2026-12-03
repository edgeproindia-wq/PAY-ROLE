import json

from django.test import TestCase
from django.urls import reverse

from .models import Company, Employee, User
from .salary_mgmt import seed_defaults
from .salary_mgmt_models import SalaryTemplate


class SalaryStructureFillTests(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('sfo', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.emp_user = User.objects.create_user('sfe', 'e@a.com', 'Zx#Quartz7788', role='EMPLOYEE', company=self.co)
        self.client.force_login(self.owner)
        seed_defaults(self.co)
        seed_defaults(self.other)
        self.t = SalaryTemplate.objects.filter(company=self.co).first()

    def test_page_has_template_fill_box(self):
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, 'Fill from Template')

    def test_lists_only_own_templates(self):
        j = self.client.get(reverse('salary_structure_fill'), {'templates': 1}).json()
        ids = {t['id'] for t in j['templates']}
        self.assertIn(self.t.pk, ids)
        self.assertFalse(ids & set(SalaryTemplate.objects.filter(company=self.other).values_list('pk', flat=True)))

    def test_fill_gives_the_four_boxes(self):
        j = self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '30000'}).json()
        self.assertTrue(j['ok'])
        self.assertEqual(j['basic'], '12000.00')
        self.assertEqual(j['hra'], '6000.00')
        gross = sum(float(j[k]) for k in ('basic', 'hra', 'conveyance', 'special_allowance'))
        self.assertAlmostEqual(gross, float(j['gross']), places=2)      # the four boxes add up to the template's gross
        self.assertIn('pf', j['estimate'])

    def test_annual_ctc(self):
        j = self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '360000', 'per': 'annual'}).json()
        self.assertEqual(j['basic'], '12000.00')

    def test_bad_input_and_other_company_template(self):
        theirs = SalaryTemplate.objects.filter(company=self.other).first()
        url = reverse('salary_structure_fill')
        self.assertEqual(self.client.get(url, {'template': theirs.pk, 'ctc': '30000'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'template': self.t.pk, 'ctc': 'abc'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'template': self.t.pk, 'ctc': '0'}).status_code, 400)

    def test_employee_cannot_use_it(self):
        self.client.force_login(self.emp_user)
        self.assertNotEqual(self.client.get(reverse('salary_structure_fill'), {'template': self.t.pk, 'ctc': '30000'}).status_code, 200)


class SalaryStructureFormTests(TestCase):
    """The full Add Employee Salary Structure pop-up: record fields saved, employees listed per company."""
    def setUp(self):
        import datetime
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('sfo2', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.client.force_login(self.owner)
        seed_defaults(self.co)
        self.emp = Employee.objects.create(company=self.co, employee_code='SF1', first_name='Sow', last_name='R', email='sf1@x.com',
                                           date_of_joining=datetime.date(2024, 4, 1), department='HR', designation='HR Executive')
        self.other_emp = Employee.objects.create(company=self.other, employee_code='SF2', first_name='Oth', last_name='R', email='sf2@x.com',
                                                 date_of_joining=datetime.date(2024, 4, 1), department='X', designation='Y')

    def test_page_has_the_full_form(self):
        r = self.client.get(reverse('salary_structure'))
        for text in ('Add Employee Salary Structure', 'Statutory &amp; other deductions', 'Monthly Net Take-Home Salary',
                     'Salary Effective Date', 'Reference Number', 'Transaction Date', 'Recalculate'):
            self.assertContains(r, text)

    def test_save_keeps_the_record_fields(self):
        from .models import SalaryStructure
        details = json.dumps({'extras': {'bonus': '1000'}, 'deductions': {'pf': {'on': True, 'amount': '1800', 'pct': '12'}, 'tds': {'on': False}}})
        r = self.client.post(reverse('salary_structure'), {
            'employee': self.emp.pk, 'basic': '15000', 'hra': '7500', 'conveyance': '1500', 'special_allowance': '6000',
            'effective_from': '2027-01-01', 'transaction_date': '2026-12-03', 'reference_no': 'SAL-1', 'remarks': 'as per policy', 'details': details})
        self.assertEqual(r.status_code, 302)
        s = SalaryStructure.objects.get(employee=self.emp)
        self.assertEqual(str(s.effective_from), '2027-01-01')
        self.assertEqual(s.reference_no, 'SAL-1')
        self.assertEqual(s.details['extras']['bonus'], '1000')
        self.assertFalse(s.details['deductions']['tds']['on'])
        self.assertEqual(s.gross_salary, 30000)

    def test_save_still_works_without_the_new_fields(self):
        from .models import SalaryStructure
        r = self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '15000', 'hra': '0', 'conveyance': '0', 'special_allowance': '0'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SalaryStructure.objects.get(employee=self.emp).details, {})

    def test_bad_details_are_refused(self):
        from .models import SalaryStructure
        r = self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '15000', 'details': '[1,2]'})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(SalaryStructure.objects.filter(employee=self.emp).exists())

    def test_employee_list_is_company_scoped_with_details(self):
        j = self.client.get(reverse('salary_structure_fill'), {'employees': 1}).json()
        codes = {e['code']: e for e in j['employees']}
        self.assertIn('SF1', codes)
        self.assertNotIn('SF2', codes)
        self.assertEqual(codes['SF1']['dept'], 'HR')
        self.assertEqual(codes['SF1']['doj'], '2024-04-01')

    def test_page_has_frequency_and_three_buttons(self):
        r = self.client.get(reverse('salary_structure'))
        for text in ('Salary Payment Frequency', 'value="update"', 'value="add"', 'sal-cancel', 'id="d_dept"', 'id="d_branch"'):
            self.assertContains(r, text)

    def test_update_changes_the_existing_structure(self):
        from .models import SalaryStructure
        self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '15000', 'hra': '0', 'conveyance': '0', 'special_allowance': '0', 'mode': 'add'})
        r = self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '20000', 'hra': '1000', 'conveyance': '0', 'special_allowance': '0', 'remarks': 'revised-zq', 'mode': 'update'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(SalaryStructure.objects.filter(employee=self.emp).count(), 1)
        s = SalaryStructure.objects.get(employee=self.emp)
        self.assertEqual(int(s.basic), 20000)
        self.assertEqual(s.remarks, 'revised-zq')

    def test_update_without_existing_structure_is_refused(self):
        from .models import SalaryStructure
        r = self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '20000', 'hra': '0', 'conveyance': '0', 'special_allowance': '0', 'mode': 'update'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'has no salary structure yet')
        self.assertFalse(SalaryStructure.objects.filter(employee=self.emp).exists())

    def test_save_on_existing_employee_does_not_overwrite(self):
        from .models import SalaryStructure
        self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '15000', 'hra': '0', 'conveyance': '0', 'special_allowance': '0', 'mode': 'add'})
        r = self.client.post(reverse('salary_structure'), {'employee': self.emp.pk, 'basic': '99999', 'hra': '0', 'conveyance': '0', 'special_allowance': '0', 'mode': 'add'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(int(SalaryStructure.objects.get(employee=self.emp).basic), 15000)

    def test_update_cannot_reach_another_company(self):
        from .models import SalaryStructure
        SalaryStructure.objects.create(employee=self.other_emp, basic=5000)
        r = self.client.post(reverse('salary_structure'), {'employee': self.other_emp.pk, 'basic': '77777', 'hra': '0', 'conveyance': '0', 'special_allowance': '0', 'mode': 'update'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(int(SalaryStructure.objects.get(employee=self.other_emp).basic), 5000)

    def test_management_page_links_to_the_add_pop_up(self):
        r = self.client.get(reverse('sm_templates'))
        self.assertContains(r, 'Add Employee Salary Structure')
        self.assertContains(r, reverse('salary_structure') + '?add=1')
