import io
import json
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .ledger_models import EmployeeLedger, LedgerEntry, default_columns
from .models import AuditLog, Company, Employee, User


class LedgerBase(TestCase):
    def setUp(self):
        self.co = Company.objects.create(name='A', contact_email='a@a.com', status='APPROVED')
        self.other = Company.objects.create(name='B', contact_email='b@b.com', status='APPROVED')
        self.owner = User.objects.create_user('lo', 'a@a.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.co)
        self.owner2 = User.objects.create_user('lo2', 'b@b.com', 'Zx#Quartz7788', role='COMPANY_OWNER', company=self.other)
        self.e1 = Employee.objects.create(company=self.co, employee_code='E1', first_name='Asha', last_name='K', date_of_joining='2026-01-01', email='e1@x.com')
        self.e2 = Employee.objects.create(company=self.co, employee_code='E2', first_name='Ravi', last_name='M', date_of_joining='2026-01-01', email='e2@x.com')
        self.o1 = Employee.objects.create(company=self.other, employee_code='O1', first_name='Other', last_name='X', date_of_joining='2026-01-01', email='o1@x.com')
        self.client.force_login(self.owner)

    def make(self, ref='L1', company=None):
        return EmployeeLedger.objects.create(company=company or self.co, name='Dec', reference_no=ref, financial_year='2026-27', period='Dec 2026')

    def save(self, led, rows, columns=None, **extra):
        body = dict(name='Dec', reference_no=led.reference_no, financial_year='2026-27', period='Dec 2026',
                    columns=columns or default_columns(), rows=rows, **extra)
        return self.client.post(reverse('ledger_save', args=[led.pk]), json.dumps(body), content_type='application/json')


class LedgerTests(LedgerBase):
    def test_create_ledger_creates_no_entries(self):
        r = self.client.post(reverse('ledger_list'), {'name': 'Adv', 'reference_no': 'LED-1', 'financial_year': '2026-27', 'period': 'Dec'})
        led = EmployeeLedger.objects.get(reference_no='LED-1')
        self.assertRedirects(r, reverse('ledger_sheet', args=[led.pk]))
        self.assertEqual(led.company, self.co)
        self.assertEqual(led.entries.count(), 0)                       # nothing auto-generated for 2 employees
        self.client.post(reverse('ledger_list'), {'name': 'Dup', 'reference_no': 'LED-1', 'financial_year': '2026-27'})
        self.assertEqual(EmployeeLedger.objects.filter(company=self.co).count(), 1)

    def test_single_and_multiple_employees_and_totals(self):
        led = self.make()
        r = self.save(led, [{'id': 'E1', 'name': '', 'v': {'Basic': '25,000', 'HRA': '12500', 'PF': '3000'}},
                            {'id': 'E2', 'name': 'Ravi M', 'v': {'Basic': '20000', 'Advance': '1500.50'}},
                            {'id': 'Z9', 'name': 'Manual Person', 'v': {'Bonus': '100'}}, {'id': '', 'name': '', 'v': {}}])
        self.assertEqual(r.status_code, 200, r.content)
        es = list(led.entries.order_by('id'))
        self.assertEqual(len(es), 3)                                   # the empty row is ignored
        self.assertEqual(es[0].employee, self.e1); self.assertEqual(es[0].emp_name, 'Asha K')
        self.assertEqual((es[0].earnings, es[0].deductions, es[0].net), (Decimal('37500.00'), Decimal('3000.00'), Decimal('34500.00')))
        self.assertEqual(es[1].net, Decimal('18499.50'))
        self.assertIsNone(es[2].employee)                              # manual person not in master
        self.assertEqual(es[2].emp_name, 'Manual Person')

    def test_decimal_validation(self):
        led = self.make()
        for bad in ('abc', '-5', '1e400', 'NaN', 'Infinity'):
            r = self.save(led, [{'id': 'E1', 'v': {'Basic': bad}}])
            self.assertEqual(r.status_code, 400, bad)
        self.assertEqual(led.entries.count(), 0)
        r = self.save(led, [{'id': 'E1', 'v': {'Basic': '0.1'}}, {'id': 'E2', 'v': {'Basic': '0.2'}}])
        self.assertEqual(sum(e.earnings for e in led.entries.all()), Decimal('0.30'))

    def test_row_without_employee_and_bad_columns_rejected(self):
        led = self.make()
        self.assertEqual(self.save(led, [{'id': '', 'name': '', 'v': {'Basic': '5'}}]).status_code, 400)
        dup = [{'n': 'A', 't': 'E'}, {'n': 'a', 't': 'D'}]
        self.assertEqual(self.save(led, [], columns=dup).status_code, 400)

    def test_edit_updates_and_removed_row_is_voided_not_deleted(self):
        led = self.make()
        self.save(led, [{'id': 'E1', 'v': {'Basic': '1000'}}, {'id': 'E2', 'v': {'Basic': '2000'}}])
        a, b = list(led.entries.order_by('id'))
        r = self.save(led, [{'eid': a.pk, 'id': 'E1', 'v': {'Basic': '1500', 'PF': '100'}}])
        j = r.json()
        self.assertEqual((j['added'], j['changed'], j['voided']), (0, 1, 1))
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual(a.net, Decimal('1400.00'))
        self.assertTrue(b.is_void)
        self.assertTrue(LedgerEntry.objects.filter(pk=b.pk).exists())  # kept for audit
        self.assertTrue(AuditLog.objects.filter(details__contains='voided').exists())

    def test_cannot_update_entry_of_another_ledger(self):
        led, led2 = self.make('L1'), self.make('L2')
        self.save(led2, [{'id': 'E1', 'v': {'Basic': '100'}}])
        foreign = led2.entries.first()
        self.save(led, [{'eid': foreign.pk, 'id': 'E2', 'v': {'Basic': '999'}}])
        foreign.refresh_from_db()
        self.assertEqual(foreign.earnings, Decimal('100.00'))          # untouched
        self.assertEqual(led.entries.count(), 1)                       # treated as a new row in this ledger

    def test_company_isolation(self):
        theirs = self.make('ZQX-THEIRS', company=self.other)
        self.assertEqual(self.client.get(reverse('ledger_sheet', args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.save(theirs, [{'id': 'O1', 'v': {'Basic': '1'}}]).status_code, 404)
        self.assertEqual(self.client.get(reverse('ledger_export_xlsx', args=[theirs.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('ledger_export_pdf', args=[theirs.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('ledger_list')), 'ZQX-THEIRS')
        mine = self.make('M1')
        r = self.save(mine, [{'id': 'O1', 'name': '', 'v': {'Basic': '5'}}])    # another company's employee ID
        self.assertEqual(r.status_code, 200)
        en = mine.entries.get()
        self.assertIsNone(en.employee)                                 # never linked across companies
        self.assertEqual(en.emp_name, '')

    def test_closed_ledger_is_locked(self):
        led = self.make()
        self.client.post(reverse('ledger_status', args=[led.pk]))
        led.refresh_from_db(); self.assertEqual(led.status, 'CLOSED')
        self.assertEqual(self.save(led, [{'id': 'E1', 'v': {'Basic': '1'}}]).status_code, 409)
        self.client.post(reverse('ledger_status', args=[led.pk]))
        self.assertEqual(self.save(led, [{'id': 'E1', 'v': {'Basic': '1'}}]).status_code, 200)

    def test_exports(self):
        from openpyxl import load_workbook
        led = self.make()
        self.save(led, [{'id': 'E1', 'v': {'Basic': '1000', 'PF': '100'}}, {'id': 'E2', 'name': '=HYPERLINK("x")', 'v': {'Basic': '500'}}])
        r = self.client.get(reverse('ledger_export_xlsx', args=[led.pk]))
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        rows = [[c.value for c in row] for row in ws.iter_rows()]
        flat = [v for row in rows for v in row]
        self.assertIn(1500.0, flat)                                    # total earnings
        self.assertIn(1400.0, flat)                                    # total net
        self.assertFalse(any(isinstance(v, str) and v.startswith('=') for v in flat))   # formula injection neutralised
        p = self.client.get(reverse('ledger_export_pdf', args=[led.pk]))
        self.assertEqual(p.status_code, 200); self.assertTrue(p.content.startswith(b'%PDF'))

    def test_pages_render_and_sidebar_link(self):
        led = self.make()
        self.save(led, [{'id': 'E1', 'v': {'Basic': '1000'}}])
        for name, args in (('ledger_list', []), ('ledger_sheet', [led.pk])):
            r = self.client.get(reverse(name, args=args))
            self.assertEqual(r.status_code, 200)
        self.assertContains(self.client.get(reverse('ledger_list')), 'Employee Ledgers')
        self.assertContains(self.client.get(reverse('ledger_sheet', args=[led.pk])), 'E1')

    def test_employee_sees_only_own_entries_and_no_management(self):
        led = self.make()
        self.save(led, [{'id': 'E1', 'v': {'Basic': '1000'}}, {'id': 'E2', 'v': {'Basic': '7777'}}])
        u = User.objects.create_user('asha', 'asha@x.com', 'Zx#Quartz7788', role='EMPLOYEE', company=self.co)
        self.e1.user = u; self.e1.save()
        self.client.force_login(u)
        r = self.client.get(reverse('my_ledger'))
        self.assertContains(r, '1000.00'); self.assertNotContains(r, '7777.00')
        for name, args in (('ledger_list', []), ('ledger_sheet', [led.pk])):
            self.assertIn(self.client.get(reverse(name, args=args)).status_code, (302, 403))
        self.assertIn(self.client.post(reverse('ledger_save', args=[led.pk]), '{}', content_type='application/json').status_code, (302, 403))
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(reverse('my_ledger')).status_code, 403)

    def test_payroll_admin_allowed(self):
        pa = User.objects.create_user('pa', 'pa@a.com', 'Zx#Quartz7788', role='PAYROLL_ADMIN', company=self.co)
        self.client.force_login(pa)
        self.assertEqual(self.client.get(reverse('ledger_list')).status_code, 200)


class LedgerApplicableTests(LedgerBase):
    def test_sheet_has_per_employee_deduction_switches(self):
        led = self.make()
        r = self.client.get(reverse('ledger_sheet', args=[led.pk]))
        self.assertContains(r, 'class="ap"')
        self.assertContains(r, 'Untick (for example PF or TDS)')

    def test_employee_without_pf_saves_with_no_pf_amount(self):
        led = self.make()
        self.save(led, [{'id': 'E1', 'name': '', 'v': {'Basic': '20000', 'PF': '', 'TDS': ''}},
                        {'id': 'E2', 'name': '', 'v': {'Basic': '20000', 'PF': '1800', 'TDS': '500'}}])
        a, b = led.entries.order_by('id')
        self.assertNotIn('PF', a.amounts)
        self.assertEqual(a.deductions, 0)
        self.assertEqual(b.deductions, 2300)


class LedgerFillTests(LedgerBase):
    def test_fill_from_template_and_ctc(self):
        from .salary_mgmt import seed_defaults
        from .salary_mgmt_models import SalaryTemplate
        seed_defaults(self.co)
        t = SalaryTemplate.objects.filter(company=self.co).first()
        r = self.client.get(reverse('ledger_fill'), {'template': t.pk, 'ctc': '30000'})
        j = r.json()
        self.assertTrue(j['ok'])
        self.assertEqual(j['earnings']['Basic'], '12000.00')            # 40% of CTC
        self.assertEqual(j['earnings']['HRA'], '6000.00')               # 50% of Basic
        self.assertIn('PF', j['deductions'])

    def test_fill_rejects_bad_input_and_other_company_template(self):
        from .salary_mgmt import seed_defaults
        from .salary_mgmt_models import SalaryTemplate
        seed_defaults(self.other)
        theirs = SalaryTemplate.objects.filter(company=self.other).first()
        self.assertEqual(self.client.get(reverse('ledger_fill'), {'template': theirs.pk, 'ctc': '30000'}).status_code, 400)
        seed_defaults(self.co)
        mine = SalaryTemplate.objects.filter(company=self.co).first()
        self.assertEqual(self.client.get(reverse('ledger_fill'), {'template': mine.pk, 'ctc': 'abc'}).status_code, 400)
        self.assertEqual(self.client.get(reverse('ledger_fill'), {'template': mine.pk, 'ctc': '-5'}).status_code, 400)

    def test_sheet_offers_templates(self):
        led = self.make()
        self.assertContains(self.client.get(reverse('ledger_sheet', args=[led.pk])), 'Fill from Template')


class LedgerSalaryFormTests(LedgerBase):
    def test_effective_date_saved_and_returned(self):
        led = self.make()
        r = self.save(led, [{'id': 'E1', 'eff': '2027-01-01', 'date': '2026-12-03', 'v': {'Basic': '20000'}}])
        row = r.json()['rows'][0]
        self.assertEqual(row['eff'], '2027-01-01')
        self.assertEqual(str(led.entries.get().effective_from), '2027-01-01')
        r = self.save(led, [{'eid': row['eid'], 'id': 'E1', 'eff': '', 'v': {'Basic': '20000'}}])
        self.assertIsNone(led.entries.get().effective_from)

    def test_bad_effective_date_is_refused(self):
        led = self.make()
        r = self.save(led, [{'id': 'E1', 'eff': '01-13-2027', 'v': {'Basic': '1'}}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(led.entries.count(), 0)

    def test_sheet_page_has_the_salary_structure_form(self):
        led = self.make()
        r = self.client.get(reverse('ledger_sheet', args=[led.pk]))
        for text in ('Add Employee Salary Structure', 'Statutory &amp; other deductions', 'Monthly Net Take-Home Salary',
                     'Salary Effective Date', 'Recalculate', 'Fill from Template'):
            self.assertContains(r, text)

    def test_sheet_page_lists_only_own_employees_with_details(self):
        led = self.make()
        r = self.client.get(reverse('ledger_sheet', args=[led.pk]))
        self.assertContains(r, 'Asha K')
        self.assertNotContains(r, 'Other X')


class LedgerEntryDetailsTests(LedgerBase):
    def test_department_designation_branch_joining_saved_and_returned(self):
        led = self.make()
        r = self.save(led, [{'id': 'E1', 'dept': 'HR', 'desig': 'HR Executive', 'branch': 'Bangalore', 'doj': '2024-04-01', 'v': {'Basic': '20000'}}])
        row = r.json()['rows'][0]
        self.assertEqual((row['dept'], row['desig'], row['branch'], row['doj']), ('HR', 'HR Executive', 'Bangalore', '2024-04-01'))
        en = led.entries.get()
        self.assertEqual((en.emp_department, en.emp_designation, en.emp_branch, str(en.joining_date)), ('HR', 'HR Executive', 'Bangalore', '2024-04-01'))

    def test_bad_joining_date_refused(self):
        led = self.make()
        self.assertEqual(self.save(led, [{'id': 'E1', 'doj': 'tomorrow', 'v': {'Basic': '1'}}]).status_code, 400)

    def test_dropdowns_list_only_own_company_org_names(self):
        from .org_models import Branch, Department, Designation
        Department.objects.create(company=self.co, name='Accounts')
        Department.objects.create(company=self.other, name='Secret Dept')
        Designation.objects.create(company=self.co, name='Senior Detailer')
        Branch.objects.create(company=self.co, name='Hosur')
        led = self.make()
        r = self.client.get(reverse('ledger_sheet', args=[led.pk]))
        self.assertContains(r, '<option>Accounts</option>')
        self.assertContains(r, '<option>Senior Detailer</option>')
        self.assertContains(r, '<option>Hosur</option>')
        self.assertNotContains(r, 'Secret Dept')

    def test_form_has_update_and_save_buttons(self):
        led = self.make()
        r = self.client.get(reverse('ledger_sheet', args=[led.pk]))
        self.assertContains(r, 'id="m_update"')
        self.assertContains(r, 'id="m_save"')
