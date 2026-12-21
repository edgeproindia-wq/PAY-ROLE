from django.urls import reverse

from .tests_company_isolation import TwoCompanyFixture


class RunDetailSheetTests(TwoCompanyFixture):
    def test_run_page_lists_employees_in_the_sheet_columns(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_detail', args=[self.runA.pk]))
        self.assertEqual(r.status_code, 200)
        for h in ('Basic pay after LOP', 'Other Allowance', 'Advance salary', 'Actual Net', 'Total CTC'):
            self.assertContains(r, '<th>%s</th>' % h)
        self.assertContains(r, self.a1.employee_code)
        self.assertContains(r, 'Total')
        self.assertIn('sheet', r.context['totals'])

    def test_other_company_run_is_still_blocked(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payroll_run_detail', args=[self.runB.pk]))
        self.assertIn(r.status_code, (403, 404))
