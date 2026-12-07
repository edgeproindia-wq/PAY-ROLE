import datetime
from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from .models import Employee, InvestmentDeclaration, PayrollRun, PayrollRunLine, SalaryStructure
from .models_ess import BankChangeRequest, PayrollQuery
from .tests_company_isolation import make_company, make_employee, make_released_run, make_user

NAMES = ['ess_hub', 'ess_profile', 'ess_salary', 'ess_tax', 'ess_bank', 'ess_queries']


class EssBase(TestCase):
    def setUp(self):
        self.co = make_company('Ess Works Pvt Ltd')
        self.owner = make_user('essowner', 'COMPANY_OWNER', self.co)
        self.emp = make_employee(self.co, 'ES1', 'Asha', 'Rao', login='essemp')
        self.emp.pan_number, self.emp.aadhar_number, self.emp.bank_account_no, self.emp.bank_name = 'ABCDE1234F', '123412341234', '111122223333', 'SBI'
        self.emp.save()
        SalaryStructure.objects.create(employee=self.emp, basic=D('20000'), hra=D('8000'), conveyance=D('1600'), special_allowance=D('10400'))
        self.run, self.line = make_released_run(self.co, self.emp, 'PS-ESS-1', 'October 2026')
        PayrollRunLine.objects.filter(pk=self.line.pk).update(tds=D('500'), pf=D('1800'))
        self.client.force_login(self.emp.user)


class PagesTests(EssBase):
    def test_every_page_loads_for_the_employee(self):
        for n in NAMES:
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)

    def test_hr_pages_and_other_roles(self):
        for n in ('hr_bank_requests', 'hr_payroll_queries'):
            self.assertNotEqual(self.client.get(reverse(n)).status_code, 200, n)       # an employee cannot open the HR inboxes
        self.client.force_login(self.owner)
        for n in ('hr_bank_requests', 'hr_payroll_queries'):
            self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        for n in NAMES:
            self.assertNotEqual(self.client.get(reverse(n)).status_code, 200, n)       # the owner has no employee self-service pages

    def test_profile_masks_pan_and_aadhaar(self):
        page = self.client.get(reverse('ess_profile'))
        self.assertContains(page, 'Asha')
        self.assertNotContains(page, 'ABCDE1234F')
        self.assertNotContains(page, '123412341234')

    def test_salary_shows_structure_and_deductions(self):
        page = self.client.get(reverse('ess_salary'))
        self.assertContains(page, 'Special allowance')
        self.assertContains(page, '40000.00')
        self.assertContains(page, 'Estimated monthly deductions')

    def test_dashboard_links_to_the_hub(self):
        self.assertContains(self.client.get(reverse('employee_home')), 'id="essHubLink"')


class PublishGateTests(EssBase):
    def test_unpublished_payslip_is_hidden_everywhere_for_the_employee(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(payslips_published=False)       # Release switches it off until HR presses Publish
        self.assertNotContains(self.client.get(reverse('employee_home')), 'October 2026')
        self.assertNotContains(self.client.get(reverse('ess_tax')), 'October 2026')
        PayrollRun.objects.filter(pk=self.run.pk).update(payslips_published=True)
        self.assertContains(self.client.get(reverse('employee_home')), 'October 2026')
        self.assertContains(self.client.get(reverse('ess_tax')), 'October 2026')


class TaxTests(EssBase):
    def test_tax_page_projects_and_lists_declarations(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(payslips_published=True)
        InvestmentDeclaration.objects.create(employee=self.emp, financial_year='2026-2027', section='80C', investment_type='PPF', declared_amount=D('50000'))
        page = self.client.get(reverse('ess_tax'))
        self.assertContains(page, 'Projection for the year')
        self.assertContains(page, 'PPF')
        self.assertContains(page, '500')


class BankRequestTests(EssBase):
    good = {'bank_name': 'HDFC Bank', 'account_holder_name': 'Asha Rao', 'bank_account_no': '987654321012', 'ifsc_code': 'hdfc0001234', 'bank_branch': 'Hosur', 'account_type': 'SAVINGS', 'reason': 'New salary account'}

    def test_request_does_not_change_the_master_until_hr_approves(self):
        self.client.post(reverse('ess_bank'), self.good)
        req = BankChangeRequest.objects.get()
        self.assertEqual((req.status, req.ifsc_code), ('PENDING', 'HDFC0001234'))
        self.emp.refresh_from_db()
        self.assertEqual(self.emp.bank_account_no, '111122223333')
        self.client.force_login(self.owner)
        self.client.post(reverse('hr_bank_requests'), {'act': 'approve', 'pk': req.pk})
        self.emp.refresh_from_db()
        self.assertEqual((self.emp.bank_account_no, self.emp.bank_name, self.emp.bank_status), ('987654321012', 'HDFC Bank', 'VERIFIED'))
        self.assertEqual(BankChangeRequest.objects.get().status, 'APPROVED')

    def test_reject_keeps_old_details_and_validation(self):
        self.client.post(reverse('ess_bank'), dict(self.good, ifsc_code='BAD'))
        self.client.post(reverse('ess_bank'), dict(self.good, bank_account_no='12ab'))
        self.assertEqual(BankChangeRequest.objects.count(), 0)
        self.client.post(reverse('ess_bank'), self.good)
        self.client.post(reverse('ess_bank'), self.good)                    # second while one is pending
        self.assertEqual(BankChangeRequest.objects.count(), 1)
        req = BankChangeRequest.objects.get()
        self.client.force_login(self.owner)
        self.client.post(reverse('hr_bank_requests'), {'act': 'reject', 'pk': req.pk, 'comment': 'Cheque missing'})
        self.emp.refresh_from_db()
        self.assertEqual(self.emp.bank_account_no, '111122223333')
        self.assertEqual(BankChangeRequest.objects.get().status, 'REJECTED')

    def test_other_company_owner_cannot_decide(self):
        self.client.post(reverse('ess_bank'), self.good)
        req = BankChangeRequest.objects.get()
        other = make_user('essother', 'COMPANY_OWNER', make_company('Other Ess Co'))
        self.client.force_login(other)
        self.client.post(reverse('hr_bank_requests'), {'act': 'approve', 'pk': req.pk})
        self.assertEqual(BankChangeRequest.objects.get().status, 'PENDING')

    def test_account_number_is_masked_on_the_page(self):
        page = self.client.get(reverse('ess_bank'))
        self.assertNotContains(page, '111122223333')
        self.assertContains(page, '3333')


class QueryTests(EssBase):
    def test_raise_answer_and_close(self):
        self.client.post(reverse('ess_queries'), {'category': 'PAYSLIP', 'subject': 'HRA looks low', 'message': 'Please check my HRA for October.'})
        qy = PayrollQuery.objects.get()
        self.assertEqual(qy.status, 'OPEN')
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse('hr_payroll_queries')), 'HRA looks low')
        self.client.post(reverse('hr_payroll_queries'), {'pk': qy.pk, 'reply': 'HRA is 40 percent of basic.'})
        qy.refresh_from_db()
        self.assertEqual(qy.status, 'ANSWERED')
        self.client.force_login(self.emp.user)
        self.assertContains(self.client.get(reverse('ess_queries')), 'HRA is 40 percent of basic.')
        self.client.post(reverse('ess_queries'), {'act': 'close', 'pk': qy.pk})
        qy.refresh_from_db()
        self.assertEqual(qy.status, 'CLOSED')

    def test_empty_question_is_refused_and_queries_are_private(self):
        self.client.post(reverse('ess_queries'), {'category': 'PAYSLIP', 'subject': '', 'message': ''})
        self.assertEqual(PayrollQuery.objects.count(), 0)
        other_emp = make_employee(self.co, 'ES2', 'Ravi', 'K', login='essemp2')
        PayrollQuery.objects.create(employee=other_emp, company=self.co, subject='Secret subject', message='x')
        self.assertNotContains(self.client.get(reverse('ess_queries')), 'Secret subject')
