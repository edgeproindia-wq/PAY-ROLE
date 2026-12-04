import datetime
import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import Company, Employee, SalaryStructure, User

HEAD = ['Employee ID', 'Employee Name', 'Basic Salary', 'HRA', 'Conveyance Allowance', 'Special Allowance', 'Bonus', 'PF Applicable', 'TDS Applicable', 'Salary Effective Date', 'Reference Number']


def xlsx(rows, head=HEAD):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(head)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('s.xlsx', buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


class BulkBase(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('bko', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.client.force_login(self.owner)
        d = datetime.date(2024, 4, 1)
        mk = lambda co, c, e: Employee.objects.create(company=co, employee_code=c, first_name='N' + c, last_name='L', email=e, date_of_joining=d, department='HR', designation='X')
        self.e1, self.e2, self.e3 = mk(self.co, 'BK1', 'bk1@x.com'), mk(self.co, 'BK2', 'bk2@x.com'), mk(self.co, 'BK3', 'bk3@x.com')
        self.foreign = mk(self.other, 'BKF', 'bkf@x.com')

    def post(self, f, step='check', update=False):
        return self.client.post(reverse('salary_structure_bulk'), {'file': f, 'step': step, 'update': '1' if update else '0'})


class BulkTests(BulkBase):
    def test_page_has_button_and_template(self):
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, 'Bulk Upload (Excel)')
        t = self.client.get(reverse('salary_structure_bulk_template'))
        self.assertEqual(t.status_code, 200)
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(t.content)).worksheets[0]
        codes = [c.value for c in ws['A']]
        self.assertIn('BK1', codes)
        self.assertNotIn('BKF', codes)

    def test_check_saves_nothing(self):
        j = self.post(xlsx([['BK1', '', 20000, 10000, 2000, 8000, 1000, 'Yes', 'No', '2027-01-01', 'R1']])).json()
        self.assertEqual(j['counts']['add'], 1)
        self.assertEqual(SalaryStructure.objects.count(), 0)

    def test_import_adds_rows_with_details(self):
        j = self.post(xlsx([['BK1', '', '20,000', 10000, 2000, 8000, 1000, 'Yes', 'No', '2027-01-01', 'R1'],
                            ['BK2', '', 15000, '', '', '', '', '', '', '', '']]), step='import').json()
        self.assertEqual(j['applied'], 2)
        s = SalaryStructure.objects.get(employee=self.e1)
        self.assertEqual(int(s.basic), 20000)
        self.assertEqual(s.gross_salary, 40000)
        self.assertEqual(str(s.effective_from), '2027-01-01')
        self.assertEqual(s.reference_no, 'R1')
        self.assertEqual(s.details['extras']['bonus'], '1000')
        self.assertFalse(s.details['deductions']['tds']['on'])
        self.assertTrue(s.details['deductions']['pf']['on'])
        self.assertEqual(int(SalaryStructure.objects.get(employee=self.e2).basic), 15000)

    def test_other_company_employee_is_refused(self):
        j = self.post(xlsx([['BKF', '', 99999, 0, 0, 0, 0, '', '', '', '']]), step='import').json()
        self.assertEqual(j['applied'], 0)
        self.assertEqual(j['counts']['error'], 1)
        self.assertFalse(SalaryStructure.objects.filter(employee=self.foreign).exists())

    def test_bad_rows_do_not_stop_good_rows(self):
        j = self.post(xlsx([['BK1', '', 'abc', 0, 0, 0, 0, '', '', '', ''], ['BK2', '', 0, 0, 0, 0, 500, '', '', '', ''],
                            ['BK3', '', 12000, 0, 0, 0, 0, 'maybe', '', '', ''], ['BK1', '', 5000, 0, 0, 0, 0, '', '', '', ''],
                            ['BK2', '', 12000, -5, 0, 0, 0, '', '', '', ''], ['NOPE', '', 5000, 0, 0, 0, 0, '', '', '', '']]), step='import').json()
        self.assertEqual(j['counts']['error'], 6 - j['counts']['add'])
        self.assertEqual(SalaryStructure.objects.count(), j['applied'])

    def test_blank_template_rows_are_ignored(self):
        j = self.post(xlsx([['BK1', 'N', '', '', '', '', '', '', '', '', ''], ['BK2', 'N', 10000, 0, 0, 0, 0, '', '', '', '']]), step='import').json()
        self.assertEqual(j['applied'], 1)
        self.assertEqual(j['counts']['blank'], 1)
        self.assertEqual(j['counts']['error'], 0)

    def test_existing_is_skipped_unless_update(self):
        SalaryStructure.objects.create(employee=self.e1, basic=10000)
        j = self.post(xlsx([['BK1', '', 30000, 0, 0, 0, 0, '', '', '', '']]), step='import').json()
        self.assertEqual(j['counts']['skip'], 1)
        self.assertEqual(int(SalaryStructure.objects.get(employee=self.e1).basic), 10000)
        j = self.post(xlsx([['BK1', '', 30000, 0, 0, 0, 0, '', '', '', '']]), step='import', update=True).json()
        self.assertEqual(j['applied'], 1)
        self.assertEqual(int(SalaryStructure.objects.get(employee=self.e1).basic), 30000)

    def test_missing_column_is_explained(self):
        r = self.post(xlsx([['BK1', 100]], head=['Employee ID', 'Amount']))
        self.assertEqual(r.status_code, 400)
        self.assertIn('Basic Salary', r.json()['error'])

    def test_wrong_file_type_and_no_file(self):
        r = self.post(SimpleUploadedFile('s.txt', b'hello'))
        self.assertEqual(r.status_code, 400)
        r = self.client.post(reverse('salary_structure_bulk'), {'step': 'check'})
        self.assertEqual(r.status_code, 400)

    def test_csv_works(self):
        f = SimpleUploadedFile('s.csv', b'Employee ID,Basic\nBK1,12000\n')
        j = self.post(f, step='import').json()
        self.assertEqual(j['applied'], 1)

    def test_employee_role_cannot_use_it(self):
        u = User.objects.create_user('bke', 'e@a.com', 'Zx#Quartz7788', role='EMPLOYEE', company=self.co)
        self.client.force_login(u)
        r = self.post(xlsx([['BK1', '', 20000, 0, 0, 0, 0, '', '', '', '']]), step='import')
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(SalaryStructure.objects.exists())
