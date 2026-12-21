import io
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine, SalaryStructure
from .models_features import Loan
from .tests import make_company, make_employee, make_user
from django.test import TestCase


def sheet(rows):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append([None] * 10 + ['=SUM(K3:K80)'])
    ws.append(['Employee code', 'Name ', 'GROSS', 'Advance salary', 'Reimbursement'])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile('s.xlsx', buf.getvalue())


class AdvanceUploadTests(TestCase):
    def setUp(self):
        self.co = make_company('Adv Up Co')
        self.other = make_company('Other Co')
        self.owner = make_user('aupowner', 'COMPANY_OWNER', self.co)
        self.e1 = make_employee(self.co, 'AU1', 'au1@example.com')
        self.e2 = make_employee(self.co, 'AU2', 'au2@example.com')
        self.foreign = make_employee(self.other, 'AUF', 'auf@example.com')
        for e in (self.e1, self.e2):
            SalaryStructure.objects.create(employee=e, basic=20000, hra=8000, conveyance=1600, special_allowance=10400)
        self.client.force_login(self.owner)

    def post(self, rows, step='check', month='2026-09'):
        return self.client.post(reverse('hr_advance_upload'), {'file': sheet(rows), 'month': month, 'step': step})

    def test_check_saves_nothing_and_import_creates_active_advances(self):
        rows = [['AU1', 'x', 1, 8000, 100], ['AU2', 'y', 1, 0, 0], ['AUF', 'z', 1, 5000, 0]]
        r = self.post(rows)
        self.assertEqual(r.context['counts']['add'], 1)
        self.assertEqual(r.context['counts']['error'], 1)                 # other company's employee
        self.assertEqual(Loan.objects.count(), 0)
        self.post(rows, step='import')
        a = Loan.objects.get()
        self.assertEqual((a.employee, a.status, a.loan_amount, a.emi_amount, a.loan_type), (self.e1, 'ACTIVE', D('8000'), D('8000'), 'SALARY_ADVANCE'))

    def test_importing_twice_does_not_double_the_advance(self):
        rows = [['AU1', 'x', 1, 8000, 0]]
        self.post(rows, step='import')
        self.post(rows, step='import')
        self.assertEqual(Loan.objects.count(), 1)

    def test_payroll_deducts_the_advance_and_pays_the_balance(self):
        self.post([['AU1', 'x', 1, 8000, 0]], step='import')
        self.client.post(reverse('payroll_combined'), {'action': 'create', 'month': 'September 2026'}, follow=True)
        run = PayrollRun.objects.get(company=self.co, month='September 2026')
        l1 = PayrollRunLine.objects.get(payroll_run=run, employee=self.e1)
        l2 = PayrollRunLine.objects.get(payroll_run=run, employee=self.e2)
        self.assertEqual(l1.advance_deduction, D('8000.00'))
        self.assertEqual(l2.advance_deduction, D('0.00'))
        self.assertEqual(l2.net_pay - l1.net_pay, D('8000.00'))

    def test_monthly_recovery_column_splits_the_advance(self):
        from .tests_advance_upload import sheet as _s  # noqa
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(['Employee code', 'Advance salary', 'Monthly recovery'])
        ws.append(['AU1', 9000, 3000])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.post(reverse('hr_advance_upload'), {'file': SimpleUploadedFile('s.xlsx', buf.getvalue()), 'month': '2026-09', 'step': 'import'})
        a = Loan.objects.get()
        self.assertEqual((a.loan_amount, a.emi_amount, a.tenure_months), (D('9000'), D('3000'), 3))

    def test_missing_advance_column_is_reported(self):
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.append(['Employee code', 'Name'])
        buf = io.BytesIO()
        wb.save(buf)
        r = self.client.post(reverse('hr_advance_upload'), {'file': SimpleUploadedFile('s.xlsx', buf.getvalue()), 'month': '2026-09', 'step': 'check'})
        self.assertContains(r, 'No')
        self.assertEqual(Loan.objects.count(), 0)
