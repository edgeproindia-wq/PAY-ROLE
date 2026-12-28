from django.test import TestCase
from django.urls import reverse

from .tests import make_company, make_employee, make_user


class ReportGridTests(TestCase):
    def test_report_page_has_grid_lines(self):
        co = make_company('Grid Co')
        owner = make_user('gr_owner', 'COMPANY_OWNER', co)
        e = make_employee(co, 'GR001', 'gr1@x.test')
        self.client.force_login(owner)
        for params in ({'month': '2026-12'}, {'month': '2026-12', 'emp': e.pk}):
            r = self.client.get(reverse('attendance_report'), params)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, 'report-grid')
