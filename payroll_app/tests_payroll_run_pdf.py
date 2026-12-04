from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .payroll_run_pdf import _inr
from .tests_company_isolation import TwoCompanyFixture


class PayrollRunPdfTests(TwoCompanyFixture):
    def test_indian_grouping(self):
        self.assertEqual(_inr(Decimal('25000')), '25,000.00')
        self.assertEqual(_inr(Decimal('1250000.5')), '12,50,000.50')
        self.assertEqual(_inr(Decimal('999')), '999.00')
        self.assertEqual(_inr(None), '0.00')

    def test_owner_downloads_a_pdf(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_pdf', args=[self.runA.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))
        self.assertIn('Payroll_August_2026.pdf', r['Content-Disposition'])

    def test_run_page_has_the_pdf_button(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_detail', args=[self.runA.pk]))
        self.assertContains(r, 'Download PDF')
        self.assertContains(r, reverse('payroll_run_download_pdf', args=[self.runA.pk]))

    def test_other_company_run_is_blocked(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_download_pdf', args=[self.runB.pk]))
        self.assertIn(r.status_code, (403, 404))
        self.assertNotIn(b'%PDF', r.content[:5])

    def test_employee_cannot_download(self):
        self.client.force_login(self.a1.user)
        r = self.client.get(reverse('payroll_run_download_pdf', args=[self.runA.pk]))
        self.assertIn(r.status_code, (302, 403, 404))
        self.assertFalse(r.content.startswith(b'%PDF'))
