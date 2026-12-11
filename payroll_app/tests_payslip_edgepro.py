import io

from pypdf import PdfReader

from .models import PayrollRun
from .payslip_edgepro import build_edgepro_payslip
from .pdf import build_payslip_pdf
from .tests_reports import RepBase, emp, line


def _text(data):
    return ' '.join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)


class EdgeProPayslipTests(RepBase):
    def _line(self, code='E9', **kw):
        e = emp(self.co, code, code.lower() + '@r.test')
        e.bank_account_no, e.ifsc_code, e.work_location = '123456789012', 'TMBL0000248', 'Hosur'
        e.save()
        run = PayrollRun.objects.create(company=self.co, month='April 2026', status='RELEASED')
        return line(run, e, 30000)

    def test_layout_sections_and_numbers(self):
        l = self._line()
        data = build_edgepro_payslip(l)
        self.assertTrue(data.startswith(b'%PDF'))
        self.assertEqual(len(PdfReader(io.BytesIO(data)).pages), 1)
        t = _text(data)
        for s in ('PAYSLIP', 'For the Month of Apr 2026', 'EMPLOYEE INFORMATION', 'PAYMENT INFORMATION', 'SALARY BREAKDOWN',
                  'EARNINGS', 'DEDUCTIONS', 'Total Earnings', 'Total Deductions', 'NET PAY', 'In Words', 'Employee Signature',
                  'Authorised Signatory', 'computer-generated payslip', 'TMBL0000248', 'HOSUR', '01 Apr to 30 Apr 2026', 'Paid Days'):
            self.assertIn(s, t.replace('P A Y S L I P', 'PAYSLIP'))
        self.assertIn('XXXXXXXX9012', t)
        self.assertNotIn('123456789012', t)
        self.assertIn(f'{l.net_pay:,.2f}', t)

    def test_default_pdf_uses_new_layout(self):
        self.assertIn('SALARY BREAKDOWN', _text(build_payslip_pdf(self._line('E10'))))
