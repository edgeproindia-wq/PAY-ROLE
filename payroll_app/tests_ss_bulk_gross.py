import io

from django.core.files.uploadedfile import SimpleUploadedFile

from .models import SalaryStructure
from .tests_ss_bulk import BulkBase, xlsx

NAMMA_HEAD = ['Employee code', 'Option', 'Bank Type HDFC', 'Account Number', 'IFSC (IF other than HDFC)', 'Name ', 'Location', 'GROSS',
              'Basic (31.1315%)', 'Total leaves', 'LOP', 'Basic pay after LOP', 'HRA (50%)', 'Other Allowance (50%)', 'PF', 'PT', 'TDS 7%',
              'Deduction', 'Net Salary', 'Advance salary', 'Reimbursement', 'Over Time', 'Actual Net', 'Total CTC']


def namma(rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append([None] * 10 + ['=SUM(K3:K80)'])              # a totals row above the headings, as in the Namma sheet
    ws.append(NAMMA_HEAD)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('n.xlsx', buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def row(code, gross, pt=200, reimb=1400, ot=13392):
    return [code, 'Option 2', 'Yes', '', '', 'X', 'Hosur', gross, None, 0, None, None, None, None, None, pt, None, None, None, 0, reimb, ot, None, None]


class GrossUploadTests(BulkBase):
    def test_namma_sheet_loads_by_gross_with_a_totals_row_above_the_headings(self):
        j = self.post(namma([row('BK1', 87000), row('BK2', 30000)]), step='import').json()
        self.assertTrue(j['ok'], j)
        self.assertEqual(j['applied'], 2)
        s = SalaryStructure.objects.get(employee=self.e1)
        self.assertEqual((s.basic, s.hra, s.special_allowance, s.conveyance), (43500, 21750, 21750, 0))
        self.assertEqual(s.details.get('extras', {}), {})                     # Reimbursement / Over Time columns of a monthly sheet are not saved as pay
        self.assertEqual(SalaryStructure.objects.get(employee=self.e2).basic, 15000)

    def test_bad_gross_is_reported_and_blank_is_ignored(self):
        j = self.post(namma([row('BK1', 'abc'), row('BK2', None)])).json()
        self.assertEqual(j['counts']['error'], 1)
        self.assertEqual(j['counts']['add'], 0)
        self.assertIn('GROSS', [r['msg'] for r in j['rows']][0])

    def test_old_basic_salary_format_still_works(self):
        j = self.post(xlsx([['BK1', '', 20000, 10000, 2000, 8000, 1000, 'Yes', 'No', '2027-01-01', 'R1']])).json()
        self.assertEqual(j['counts']['add'], 1)

    def test_file_with_neither_basic_nor_gross_is_refused(self):
        j = self.post(xlsx([['BK1', 'x']], head=['Employee ID', 'Employee Name'])).json()
        self.assertFalse(j['ok'])
        self.assertIn('Basic Salary (or GROSS)', j['error'])
