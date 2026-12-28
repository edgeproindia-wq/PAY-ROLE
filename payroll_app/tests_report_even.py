from django.test import TestCase
from django.urls import reverse

from .tests import make_company, make_employee, make_user


class ReportEvenTests(TestCase):
    def test_employee_pdf_still_downloads(self):
        co = make_company('Even Co')
        owner = make_user('ev_owner', 'COMPANY_OWNER', co)
        e = make_employee(co, 'EV001', 'ev1@x.test')
        self.client.force_login(owner)
        r = self.client.get(reverse('attendance_report'), {'month': '2026-12', 'emp': e.pk, 'export': 'pdf'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b'%PDF'))
