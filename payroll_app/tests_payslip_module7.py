import io
import zipfile
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .models import PayrollRun, PayrollRunLine
from .models_statutory2 import EmployeeStatutory
from .payslip_extras import mask_account, payslip_extras
from .tests_company_isolation import make_company, make_employee, make_released_run, make_user


def pdf_text(data):
    """Plain text of a payslip PDF (the PDF is built uncompressed for the check)."""
    from reportlab import rl_config
    return data.decode('latin-1')


class PayslipModule7Tests(TestCase):
    def setUp(self):
        self.co = make_company('Slip Works Pvt Ltd')
        self.owner = make_user('slipowner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'SL1', 'Sita', 'Rao', login='slipemp')
        self.emp.bank_account_no, self.emp.bank_name, self.emp.pan_number, self.emp.department = '123456789012', 'HDFC Bank', 'ABCDE1234F', 'Detailing'
        self.emp.save()
        EmployeeStatutory.objects.create(employee=self.emp, uan='100200300400')
        self.run, self.line = make_released_run(self.co, self.emp, 'PS-SLIP-OCT', 'October 2026')
        PayrollRunLine.objects.filter(pk=self.line.pk).update(pf=D('1800'), esi=D('0'), tds=D('500'), lop_days=D('2.0'), basic=D('20000'))
        self.line.refresh_from_db()
        self.run2, self.line2 = make_released_run(self.co, self.emp, 'PS-SLIP-SEP', 'September 2026')
        self.run3, self.line3 = make_released_run(self.co, self.emp, 'PS-SLIP-MAR', 'March 2026')     # previous tax year

    def build(self):
        from reportlab import rl_config
        old = rl_config.pageCompression
        rl_config.pageCompression = 0
        try:
            from .pdf import build_payslip_pdf
            return build_payslip_pdf(self.line).decode('latin-1')
        finally:
            rl_config.pageCompression = old

    def test_account_is_masked(self):
        self.assertEqual(mask_account('123456789012'), 'XXXXXXXX9012')
        self.assertEqual(mask_account(''), '-')
        text = self.build()
        self.assertIn('XXXXXXXX9012', text)
        self.assertNotIn('123456789012', text)

    def test_uan_pan_department_paid_and_lop_days_are_on_the_pdf(self):
        text = self.build()
        for needle in ('100200300400', 'ABCDE1234F', 'Detailing', '29.00', '2.00', 'Employer Contributions', 'Year to Date'):
            self.assertIn(needle, text, needle)

    def test_extras_values(self):
        x = payslip_extras(self.line)
        self.assertEqual(x['uan'], '100200300400')
        self.assertEqual(x['paid_days'], D('29'))
        self.assertEqual(x['employer']['epf'] + x['employer']['eps'], D('2400.00'))       # 12% of Rs 20,000: the ceiling is Rs 25,000 from 17 Sep 2026
        self.assertEqual(x['ytd']['earnings'], D('60000'))                                   # October + September, not March
        self.assertEqual(x['ytd']['pf'], D('1800'))

    def test_detail_page_shows_extras(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse('payslip_detail', args=[self.line.pk]))
        self.assertContains(page, 'id="payslipExtras"')
        self.assertContains(page, 'XXXXXXXX9012')
        self.assertContains(page, '100200300400')

    def test_bulk_zip_has_one_pdf_per_released_payslip_of_the_month(self):
        other = make_employee(self.co, 'SL2', 'Ravi', 'K', login='slipemp2')
        PayrollRunLine.objects.create(payroll_run=self.run, employee=other, payslip_number='PS-SLIP-OCT2', basic=D('10000'), gross_salary=D('12000'),
                                      total_earnings=D('12000'), net_pay=D('11000'), total_deductions=D('1000'), days_in_month=31)
        self.client.force_login(self.owner)
        resp = self.client.get(reverse('payslips_bulk_zip') + '?month=October 2026')
        self.assertEqual(resp['Content-Type'], 'application/zip')
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.endswith('.pdf') for n in names))
        self.assertEqual(self.client.get(reverse('payslips_bulk_zip') + '?month=Nothing 2020').status_code, 302)

    def test_bulk_zip_is_private_to_the_company_and_owner_only(self):
        other_co = make_company('Other Slip Co')
        other_owner = make_user('otherslip', 'COMPANY_OWNER', other_co)
        self.client.force_login(other_owner)
        self.assertEqual(self.client.get(reverse('payslips_bulk_zip') + '?month=October 2026').status_code, 302)
        self.client.force_login(self.emp.user)
        self.assertNotEqual(self.client.get(reverse('payslips_bulk_zip') + '?month=October 2026').status_code, 200)

    def test_previous_month_filter_on_the_download_page(self):
        self.client.force_login(self.owner)
        page = self.client.get(reverse('download_pdf') + '?month=September 2026')
        self.assertContains(page, 'PS-SLIP-SEP')
        self.assertNotContains(page, 'PS-SLIP-OCT')
        self.assertContains(page, 'id="bulkZipBtn"')
        self.assertContains(self.client.get(reverse('download_pdf')), 'id="payslipMonthBar"')
