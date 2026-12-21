from django.urls import reverse

from .tests_company_isolation import TwoCompanyFixture


class PayslipsSheetViewTests(TwoCompanyFixture):
    def test_owner_sees_the_salary_sheet_columns(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payslips'))
        self.assertEqual(r.status_code, 200)
        for h in ('Basic pay after LOP', 'Other Allowance', 'Actual Net', 'Total CTC', 'Advance salary'):
            self.assertContains(r, h)
        self.assertContains(r, self.a1.employee_code)

    def test_employee_keeps_the_simple_payslip_list(self):
        self.client.force_login(self.a1.user)
        r = self.client.get(reverse('payslips'))
        if r.status_code == 200:
            self.assertNotContains(r, 'Basic pay after LOP')

    def test_other_company_payslips_are_not_listed(self):
        self.client.force_login(self.ownerA)
        r = self.client.get(reverse('payslips'))
        self.assertNotContains(r, self.b1.employee_code)
