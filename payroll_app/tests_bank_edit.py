from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import BankPayment, Employee
from .tests_audit import company, employee, user
from .tests_company_isolation import make_released_run


class BankEditTests(TestCase):
    def setUp(self):
        self.c = company('Bankco')
        self.owner = user('bkown', 'COMPANY_OWNER', self.c)
        self.e = employee(self.c, 'BK1', 'bk1@ex.com')
        Employee.objects.filter(pk=self.e.pk).update(bank_account_no='', ifsc_code='', bank_name='')
        self.e.refresh_from_db()
        self.run, self.line = make_released_run(self.c, self.e, 'BK-1')
        self.other = employee(company('Bankelse'), 'ZZ9', 'zz9@ex.com')
        self.client.force_login(self.owner)

    def post(self, emp=None, **kw):
        d = {'bank_name': 'HDFC Bank', 'account_holder_name': 'Bk One', 'bank_account_no': '1234 5678 9012',
             'ifsc_code': 'hdfc0001234', 'bank_branch': 'Hosur', 'bank_status': 'VERIFIED'}
        d.update(kw)
        return self.client.post(reverse('bank_edit', args=[(emp or self.e).pk]), d, follow=True)

    def test_page_shows_edit_button_and_form(self):
        r = self.client.get(reverse('bank_transfer'))
        self.assertContains(r, 'btn-sm bank-edit-btn')
        self.assertContains(r, 'id="bankEditModal"')
        self.assertContains(r, 'Missing Bank Details')

    def test_saving_fixes_missing_details(self):
        self.post()
        self.e.refresh_from_db()
        self.assertEqual((self.e.bank_account_no, self.e.ifsc_code, self.e.bank_name), ('123456789012', 'HDFC0001234', 'HDFC Bank'))
        self.assertTrue(self.e.has_bank_details)
        r = self.client.get(reverse('bank_transfer'))
        self.assertNotContains(r, 'MISSING BANK DETAILS</span>')

    def test_bad_ifsc_and_account_are_refused(self):
        self.post(ifsc_code='BAD')
        self.post(bank_account_no='12ab')
        self.e.refresh_from_db()
        self.assertEqual((self.e.bank_account_no, self.e.ifsc_code), ('', ''))

    def test_other_company_employee_cannot_be_edited(self):
        before = self.other.bank_account_no
        r = self.client.post(reverse('bank_edit', args=[self.other.pk]), {'bank_account_no': '999999999', 'ifsc_code': 'SBIN0000001'})
        self.assertEqual(r.status_code, 404)
        self.other.refresh_from_db()
        self.assertEqual(self.other.bank_account_no, before)

    def test_employee_role_cannot_edit(self):
        emp_user = user('bkemp', 'EMPLOYEE', self.c)
        self.client.force_login(emp_user)
        r = self.client.post(reverse('bank_edit', args=[self.e.pk]), {'bank_account_no': '999999999'})
        self.assertIn(r.status_code, (302, 403))
        self.e.refresh_from_db()
        self.assertEqual(self.e.bank_account_no, '')

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(reverse('bank_edit', args=[self.e.pk])).status_code, 405)

    def test_pending_payment_takes_new_details_but_initiated_does_not(self):
        self.post()
        pay = BankPayment.objects.create(company=self.c, payroll_line=self.line, amount=Decimal('100'), bank_name='Old',
                                         account_no='111111111', ifsc_code='SBIN0000001', status='PENDING')
        self.post(bank_account_no='555555555555')
        pay.refresh_from_db()
        self.assertEqual(pay.account_no, '555555555555')
        pay.status = 'INITIATED'
        pay.save()
        self.post(bank_account_no='777777777777')
        pay.refresh_from_db()
        self.assertEqual(pay.account_no, '555555555555')

    def test_paid_row_has_no_edit_button(self):
        BankPayment.objects.create(company=self.c, payroll_line=self.line, amount=Decimal('100'), account_no='111111111',
                                   ifsc_code='SBIN0000001', status='PAID', reference_number='UTR1')
        self.assertNotContains(self.client.get(reverse('bank_transfer')), 'btn-sm bank-edit-btn')

    def test_audit_entry_written_without_full_account_number(self):
        from .models import AuditLog
        self.post()
        log = AuditLog.objects.filter(details__contains='Bank details edited').first()
        self.assertIsNotNone(log)
        self.assertNotIn('123456789012', log.details)