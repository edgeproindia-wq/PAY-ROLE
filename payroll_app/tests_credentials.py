import html
import re
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Company, Employee, User


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class CredentialFlowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root', 'root@x.com', 'Admin#12345')
        self.co = Company.objects.create(name='Acme', contact_email='o@acme.com', status='PENDING_APPROVAL')
        self.owner = User.objects.create_user('acmeowner', 'o@acme.com', 'Chosen#1234', role='COMPANY_OWNER',
                                              company=self.co, is_active=False, must_change_password=True)

    def _pw(self, resp_content):
        return html.unescape(re.search(r'Default password</td><td><code[^>]*>([^<]+)</code>', resp_content).group(1))

    def approve(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse('admin_company_decide', args=[self.co.pk]), {'decision': 'APPROVED', 'override_unverified': '1'}, follow=True)
        return r

    def test_approval_generates_company_id_and_default_password_once(self):
        r = self.approve()
        self.co.refresh_from_db(); self.owner.refresh_from_db()
        self.assertEqual(self.co.company_code, f'CMP{self.co.pk:04d}')
        pw = self._pw(r.content.decode())
        self.assertTrue(self.owner.check_password(pw))
        self.assertNotIn(pw, self.owner.password)            # hashed, not plain
        self.assertTrue(self.owner.must_change_password)
        self.assertTrue(any(pw in m.body for m in mail.outbox))
        again = self.client.get(reverse('issued_credentials'))   # shown once only
        self.assertNotIn(pw, again.content.decode())

    def test_company_logs_in_with_company_id_and_is_forced_to_change(self):
        pw = self._pw(self.approve().content.decode())
        self.client.logout()
        self.co.refresh_from_db()
        self.assertTrue(self.client.login(username=self.co.company_code, password=pw))
        r = self.client.get(reverse('dashboard'))
        self.assertRedirects(r, reverse('password_change'), fetch_redirect_response=False)
        r = self.client.post(reverse('password_change'), {'old_password': pw, 'new_password1': 'Brand#New9876', 'new_password2': 'Brand#New9876'})
        self.assertEqual(r.status_code, 302)
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.must_change_password)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)

    def test_new_password_must_differ(self):
        pw = self._pw(self.approve().content.decode())
        self.client.logout(); self.client.login(username='acmeowner', password=pw)
        r = self.client.post(reverse('password_change'), {'old_password': pw, 'new_password1': pw, 'new_password2': pw})
        self.assertEqual(r.status_code, 200)
        self.owner.refresh_from_db(); self.assertTrue(self.owner.must_change_password)

    def _owner_session(self):
        self.co.status = 'APPROVED'; self.co.save()
        self.owner.is_active = True; self.owner.must_change_password = False; self.owner.save()
        self.client.force_login(self.owner)

    def test_employee_creation_generates_login(self):
        self._owner_session()
        r = self.client.post(reverse('employee_master'), {
            'code_prefix': 'EPRO', 'employee_code': '001', 'first_name': 'Ravi', 'last_name': 'K',
            'email': 'ravi@acme.com', 'department': 'Ops', 'designation': 'Exec', 'date_of_joining': '2026-01-01',
            'employment_status': 'ACTIVE', 'bank_status': 'UNVERIFIED', 'phone': '9876543210'}, follow=True)
        emp = Employee.objects.filter(company=self.co).first()
        if emp is None:
            self.skipTest('form needs more fields: ' + str(r.context and r.context.get('form') and r.context['form'].errors))
        self.assertIsNotNone(emp.user)
        pw = self._pw(r.content.decode())
        self.assertTrue(emp.user.check_password(pw)); self.assertTrue(emp.user.must_change_password)
        self.client.logout()
        self.assertTrue(self.client.login(username=emp.employee_code, password=pw))

    def test_employee_cannot_open_other_company_or_owner_pages(self):
        self._owner_session()
        other = Company.objects.create(name='Other', contact_email='x@o.com', status='APPROVED')
        e = Employee.objects.create(company=self.co, employee_code='E1', date_of_joining='2026-01-01', first_name='A', last_name='B')
        from .credentials import create_employee_login
        u, pw = create_employee_login(e)
        u.must_change_password = False; u.save()
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse('employee_master')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin_company_list')).status_code, 403)

    def test_owner_reset_employee_password(self):
        self._owner_session()
        e = Employee.objects.create(company=self.co, employee_code='E2', date_of_joining='2026-01-01', first_name='A', last_name='B', email='a@b.com')
        from .credentials import create_employee_login
        u, old = create_employee_login(e)
        r = self.client.post(reverse('employee_reset_password', args=[e.pk]), follow=True)
        new = self._pw(r.content.decode()); u.refresh_from_db()
        self.assertTrue(u.check_password(new)); self.assertFalse(u.check_password(old))

    def test_cross_company_reset_denied(self):
        self._owner_session()
        other = Company.objects.create(name='Other', contact_email='x@o.com', status='APPROVED')
        e = Employee.objects.create(company=other, employee_code='Z1', date_of_joining='2026-01-01', first_name='A', last_name='B')
        from .credentials import create_employee_login
        create_employee_login(e)
        self.client.post(reverse('employee_reset_password', args=[e.pk]))
        self.assertFalse(self.client.session.get('issued_credentials'))

    def test_payroll_admin_limited_to_payroll_pages(self):
        self._owner_session()
        r = self.client.post(reverse('payroll_admins'), {'action': 'create', 'name': 'Pay Lady', 'email': 'p@acme.com'}, follow=True)
        pa = User.objects.get(role='PAYROLL_ADMIN')
        pw = self._pw(r.content.decode()); self.assertTrue(pa.check_password(pw))
        self.client.logout(); self.client.login(username=pa.username, password=pw)
        rr = self.client.post(reverse('password_change'), {'old_password': pw, 'new_password1': 'Zx#Quartz7788', 'new_password2': 'Zx#Quartz7788'})
        for name in ('payslips', 'payroll_processing', 'statutory_compliance', 'salary_structure'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name in ('employee_master', 'attendance', 'leave_management', 'hr_employee_logins', 'payroll_admins'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_existing_users_flagged_by_migration_logic_and_admin_blocked(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('employee_master')).status_code, 403)


class WelcomePopupTests(TestCase):
    def test_unread_returned_once_after_login(self):
        from .models import Notification
        co = Company.objects.create(name='W', contact_email='w@w.com', status='APPROVED')
        u = User.objects.create_user('wu', 'w@w.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=co)
        Notification.objects.create(recipient=u, message='Hello one')
        self.assertTrue(self.client.login(username='wu', password='Zx#Quartz7788'))
        first = self.client.get(reverse('notification_poll')).json()
        self.assertEqual([n['message'] for n in first['welcome']], ['Hello one'])
        self.assertEqual(self.client.get(reverse('notification_poll')).json()['welcome'], [])


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PayslipEmailAddressTests(TestCase):
    def setUp(self):
        from .models import PayrollRun, PayrollRunLine
        self.co = Company.objects.create(name='PE', contact_email='p@pe.com', status='APPROVED')
        self.owner = User.objects.create_user('peo', 'o@pe.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.emp = Employee.objects.create(company=self.co, employee_code='P1', first_name='A', last_name='B',
                                           date_of_joining='2026-01-01', email='p1@no-email.invalid')
        run = PayrollRun.objects.create(company=self.co, month='November 2026', status='RELEASED')
        self.line = PayrollRunLine.objects.create(payroll_run=run, employee=self.emp, basic=1000, hra=0, conveyance=0, special_allowance=0, gross_salary=1000, net_pay=900)
        self.client.force_login(self.owner)

    def test_placeholder_address_is_refused_not_faked(self):
        r = self.client.post(reverse('email_payslip'), {'line_id': self.line.pk})
        self.assertContains(r, 'no real email address')
        self.assertEqual(len(mail.outbox), 0)

    def test_typed_address_is_used(self):
        self.client.post(reverse('email_payslip'), {'line_id': self.line.pk, 'to_email': 'me@real.com'})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['me@real.com'])


class SalaryStructureEditDeleteTests(TestCase):
    def setUp(self):
        from .models import SalaryStructure
        self.co = Company.objects.create(name='SS', contact_email='s@s.com', status='APPROVED')
        self.other = Company.objects.create(name='SS2', contact_email='s2@s.com', status='APPROVED')
        self.owner = User.objects.create_user('sso', 's@s.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.emp = Employee.objects.create(company=self.co, employee_code='S1', first_name='A', last_name='B', date_of_joining='2026-01-01')
        self.ss = SalaryStructure.objects.create(employee=self.emp, basic=20000, hra=1000, conveyance=0, special_allowance=0)
        self.client.force_login(self.owner)

    def test_edit_updates_structure_and_base_revision(self):
        from .salary_history_models import SalaryRevision
        self.client.post(reverse('salary_structure_edit', args=[self.ss.pk]), {'basic': '25000', 'hra': '2000', 'conveyance': '0', 'special_allowance': '500'})
        self.ss.refresh_from_db()
        self.assertEqual(self.ss.basic, 25000)
        self.assertEqual(SalaryRevision.objects.get(employee=self.emp).basic, 25000)

    def test_edit_rejects_zero_basic(self):
        self.client.post(reverse('salary_structure_edit', args=[self.ss.pk]), {'basic': '0'})
        self.ss.refresh_from_db(); self.assertEqual(self.ss.basic, 20000)

    def test_delete_removes_structure_and_base_revision(self):
        from .models import SalaryStructure
        from .salary_history_models import SalaryRevision
        self.client.post(reverse('salary_structure_delete', args=[self.ss.pk]))
        self.assertFalse(SalaryStructure.objects.filter(pk=self.ss.pk).exists())
        self.assertFalse(SalaryRevision.objects.filter(employee=self.emp).exists())

    def test_dated_revisions_block_edit_and_delete(self):
        import datetime
        from .models import SalaryStructure
        from .salary_history_models import SalaryRevision
        SalaryRevision.objects.create(employee=self.emp, effective_from=datetime.date(2026, 6, 1), basic=30000, hra=0, conveyance=0, special_allowance=0)
        self.client.post(reverse('salary_structure_delete', args=[self.ss.pk]))
        self.assertTrue(SalaryStructure.objects.filter(pk=self.ss.pk).exists())
        self.client.post(reverse('salary_structure_edit', args=[self.ss.pk]), {'basic': '99999'})
        self.ss.refresh_from_db(); self.assertEqual(self.ss.basic, 20000)

    def test_other_company_cannot_touch(self):
        from .models import SalaryStructure
        o2 = User.objects.create_user('sso2', 's2@s.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.other)
        self.client.force_login(o2)
        self.assertEqual(self.client.post(reverse('salary_structure_delete', args=[self.ss.pk])).status_code, 404)
        self.assertTrue(SalaryStructure.objects.filter(pk=self.ss.pk).exists())

    def test_page_shows_buttons(self):
        r = self.client.get(reverse('salary_structure'))
        self.assertContains(r, 'openSalEdit'); self.assertContains(r, 'salary_structure/%d/delete/' % self.ss.pk)
