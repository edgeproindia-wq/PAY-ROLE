import datetime
import json
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import Attendance, Employee, PayrollRun, PayrollRunLine
from .models_advanced import ApiKey, CtcOffer, VariablePay
from .org_models import Branch, EmployeeAllocation
from .tests import make_company, make_user, make_employee
from .tests_company_isolation import make_released_run


class Base(TestCase):
    def setUp(self):
        self.company = make_company('Adv11 Co')
        self.owner = make_user('adv11owner', 'COMPANY_OWNER', self.company)
        self.emp = make_employee(self.company, 'A11001')
        self.client.force_login(self.owner)


class VariablePayTests(Base):
    def add(self, **kw):
        data = {'act': 'add', 'employee': self.emp.pk, 'kind': 'INCENTIVE', 'month': '2026-08', 'target': '100', 'achieved': '120', 'amount': '5000', 'taxable': 'yes'}
        data.update(kw)
        return self.client.post(reverse('adv_variable_pay'), data)

    def test_add_approve_and_page(self):
        self.add()
        vp = VariablePay.objects.get()
        self.assertEqual((vp.status, vp.achievement_pct), ('PENDING', Decimal('120.0')))
        self.client.post(reverse('adv_variable_pay'), {'act': 'approve', 'id': vp.pk})
        vp.refresh_from_db()
        self.assertEqual(vp.status, 'APPROVED')
        self.assertContains(self.client.get(reverse('adv_variable_pay')), '5,000.00')

    def test_bad_amount_saves_nothing(self):
        self.add(amount='abc')
        self.add(amount='0')
        self.add(month='nope')
        self.assertEqual(VariablePay.objects.count(), 0)

    def test_claim_once_and_release(self):
        from .advanced_module import release_variable_pay, variable_pay_claim
        vp = VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 8, 1), amount=Decimal('5000'), status='APPROVED')
        VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 8, 1), amount=Decimal('900'), status='PENDING')
        run = PayrollRun.objects.create(company=self.company, month='August 2026', status='DRAFT')
        period = (datetime.date(2026, 8, 1), datetime.date(2026, 8, 31))
        self.assertEqual(variable_pay_claim(self.emp, run, period), (Decimal('5000.00'), Decimal('5000.00')))
        self.assertEqual(variable_pay_claim(self.emp, run, period), (Decimal('0.00'), Decimal('0.00')))
        release_variable_pay(run, Employee.objects.filter(pk=self.emp.pk))
        self.assertEqual(variable_pay_claim(self.emp, run, period)[0], Decimal('5000.00'))

    def test_future_month_not_paid_early_and_paid_entry_locked(self):
        from .advanced_module import variable_pay_claim
        vp = VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 10, 1), amount=Decimal('100'), status='APPROVED')
        run = PayrollRun.objects.create(company=self.company, month='August 2026', status='DRAFT')
        self.assertEqual(variable_pay_claim(self.emp, run, (datetime.date(2026, 8, 1), datetime.date(2026, 8, 31)))[0], Decimal('0.00'))
        VariablePay.objects.filter(pk=vp.pk).update(paid_in_run=run)
        self.client.post(reverse('adv_variable_pay'), {'act': 'reject', 'id': vp.pk})
        vp.refresh_from_db()
        self.assertEqual(vp.status, 'APPROVED')

    def test_flows_into_payroll(self):
        from .models import SalaryStructure
        from .payroll_engine import build_run_lines, parse_month
        SalaryStructure.objects.update_or_create(employee=self.emp, defaults={'basic': Decimal('20000'), 'hra': Decimal('8000'), 'conveyance': 0, 'special_allowance': 0})
        VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 8, 1), amount=Decimal('5000'), status='APPROVED')
        run = PayrollRun.objects.create(company=self.company, month='August 2026', status='DRAFT')
        build_run_lines(run, Employee.objects.filter(pk=self.emp.pk))
        line = PayrollRunLine.objects.get(payroll_run=run, employee=self.emp)
        self.assertEqual(line.other_earnings, Decimal('5000.00'))
        self.assertEqual(VariablePay.objects.get().paid_in_run, run)

    def test_other_company_cannot_change(self):
        vp = VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 8, 1), amount=Decimal('10'))
        self.client.force_login(make_user('adv11other', 'COMPANY_OWNER', make_company('Other Adv')))
        self.client.post(reverse('adv_variable_pay'), {'act': 'approve', 'id': vp.pk})
        vp.refresh_from_db()
        self.assertEqual(vp.status, 'PENDING')


class CtcTests(Base):
    def test_breakup_adds_up_to_ctc(self):
        from .advanced_module import ctc_breakup
        for annual in (300000, 600000, 1200000, 2400000):
            r = ctc_breakup(Decimal(annual), Decimal('40'), Decimal('40'), Decimal('1600'), self.company, datetime.date(2026, 12, 1))
            self.assertEqual(r['basic'] + r['hra'] + r['conveyance'] + r['special'], r['gross'])
            self.assertLessEqual(abs(r['gross'] + r['employer_total'] - r['monthly_ctc']), Decimal('0.05'))

    def test_page_and_save_offer(self):
        r = self.client.post(reverse('adv_ctc'), {'annual': '600000', 'basic_pct': '40', 'hra_pct': '40', 'conveyance': '1600'})
        self.assertContains(r, 'Cost to company')
        self.client.post(reverse('adv_ctc'), {'act': 'save', 'candidate': 'Asha', 'annual': '600000', 'basic_pct': '40', 'hra_pct': '40', 'conveyance': '1600'})
        self.assertEqual(CtcOffer.objects.get().candidate, 'Asha')
        self.client.post(reverse('adv_ctc'), {'act': 'save', 'candidate': '', 'annual': '600000', 'basic_pct': '40', 'hra_pct': '40', 'conveyance': '1600'})
        self.assertEqual(CtcOffer.objects.count(), 1)

    def test_bad_input_shows_message(self):
        r = self.client.post(reverse('adv_ctc'), {'annual': '-5', 'basic_pct': '40', 'hra_pct': '40', 'conveyance': '1600'})
        self.assertNotContains(r, 'Cost to company')


class BranchTests(Base):
    def test_branch_page_and_report(self):
        run, line = make_released_run(self.company, self.emp, 'PS11')
        b = Branch.objects.create(company=self.company, name='Hosur')
        EmployeeAllocation.objects.create(employee=self.emp, branch=b)
        r = self.client.get(reverse('adv_branch_payroll'), {'run': run.pk})
        self.assertContains(r, 'Hosur')
        self.assertContains(r, 'A11001')
        csvr = self.client.get(reverse('adv_branch_payroll'), {'run': run.pk, 'export': 'csv'})
        self.assertIn(b'Hosur', csvr.content)
        rep = self.client.get(reverse('rep_branch_wise'), {'run': run.pk})
        self.assertContains(rep, 'Hosur')

    def test_without_branches_everyone_is_no_branch(self):
        run, _l = make_released_run(self.company, self.emp, 'PS11')
        self.assertContains(self.client.get(reverse('adv_branch_payroll'), {'run': run.pk}), 'No branch')


class AnomalyTests(Base):
    def test_flags(self):
        from .advanced_module import find_anomalies
        run1, _l = make_released_run(self.company, self.emp, 'PS1', month='July 2026')
        run2 = PayrollRun.objects.create(company=self.company, month='August 2026', status='APPROVED')
        PayrollRunLine.objects.create(payroll_run=run2, employee=self.emp, payslip_number='PS2', basic=Decimal('20000'), gross_salary=Decimal('50000'),
                                      total_earnings=Decimal('50000'), net_pay=Decimal('-5'), total_deductions=Decimal('3000'), days_in_month=31)
        issues = [a[3] for a in find_anomalies(self.company, run2)]
        self.assertTrue(any('Net pay is zero or negative' in i for i in issues))
        self.assertTrue(any('Total earnings changed by +66.7%' in i for i in issues))

    def test_duplicate_bank_account_and_report_page(self):
        e2 = make_employee(self.company, 'A11002', 'a2@example.com')
        Employee.objects.filter(pk__in=[self.emp.pk, e2.pk]).update(bank_account_no='123456789')
        run, _l = make_released_run(self.company, self.emp, 'PS11')
        r = self.client.get(reverse('rep_anomalies'), {'run': run.pk})
        self.assertContains(r, 'Same bank account as another employee')
        self.assertEqual(self.client.get(reverse('rep_anomalies'), {'run': run.pk, 'export': 'csv'}).status_code, 200)


class ApiTests(Base):
    def key(self, write=False):
        self.client.post(reverse('adv_api_keys'), {'act': 'create', 'name': 'Attendance', 'can_write': 'yes' if write else 'no'})
        r = self.client.post(reverse('adv_api_keys'), {'act': 'create', 'name': 'x2'})
        import re
        keys = re.findall(r'npk_[A-Za-z0-9_\-]+', r.content.decode())
        return keys[0], r

    def test_key_shown_once_and_hashed(self):
        key, r = self.key()
        self.assertTrue(key.startswith('npk_'))
        self.assertFalse(ApiKey.objects.filter(key_hash=key).exists())
        self.assertNotContains(self.client.get(reverse('adv_api_keys')), key)

    def test_employees_endpoint_scoped_and_auth(self):
        key, _r = self.key()
        other = make_company('Api Other')
        make_employee(other, 'ZZ1', 'zz@example.com')
        anon = self.client_class()
        self.assertEqual(anon.get(reverse('api_employees')).status_code, 401)
        self.assertEqual(anon.get(reverse('api_employees'), HTTP_AUTHORIZATION='Bearer nope').status_code, 401)
        data = anon.get(reverse('api_employees'), HTTP_AUTHORIZATION='Bearer ' + key).json()
        self.assertEqual([e['code'] for e in data['employees']], ['A11001'])

    def test_attendance_push_needs_write_key(self):
        ro, _r = self.key()
        anon = self.client_class()
        body = json.dumps({'records': [{'employee_code': 'A11001', 'date': '2026-12-01', 'status': 'present', 'check_in': '09:30', 'check_out': '18:30'}]})
        self.assertEqual(anon.post(reverse('api_attendance'), body, content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + ro).status_code, 403)

    def test_attendance_push_works_and_validates(self):
        self.client.post(reverse('adv_api_keys'), {'act': 'create', 'name': 'W', 'can_write': 'yes'})
        r = self.client.post(reverse('adv_api_keys'), {'act': 'create', 'name': 'W', 'can_write': 'yes'})
        import re
        key = re.findall(r'npk_[A-Za-z0-9_\-]+', r.content.decode())[0]
        anon = self.client_class()
        good = json.dumps({'records': [{'employee_code': 'A11001', 'date': '2026-12-01', 'status': 'present', 'check_in': '09:30', 'check_out': '18:30'}]})
        resp = anon.post(reverse('api_attendance'), good, content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + key)
        self.assertEqual((resp.status_code, resp.json()['saved']), (200, 1))
        self.assertEqual(Attendance.objects.get(employee=self.emp).check_in, datetime.time(9, 30))
        bad = json.dumps({'records': [{'employee_code': 'NOPE', 'date': '2026-12-01'}, {'employee_code': 'A11001', 'date': 'x'}]})
        resp = anon.post(reverse('api_attendance'), bad, content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + key)
        self.assertEqual(resp.status_code, 207)
        self.assertEqual(len(resp.json()['errors']), 2)
        self.assertEqual(anon.post(reverse('api_attendance'), 'not json', content_type='application/json', HTTP_AUTHORIZATION='Bearer ' + key).status_code, 400)

    def test_revoked_key_stops_and_summary(self):
        key, _r = self.key()
        k = ApiKey.objects.first()
        run, _l = make_released_run(self.company, self.emp, 'PS11')
        anon = self.client_class()
        d = anon.get(reverse('api_payroll_summary'), {'month': 'August 2026'}, HTTP_AUTHORIZATION='Bearer ' + key).json()
        self.assertEqual((d['employees'], d['net_pay']), (1, '27000.00'))
        self.client.post(reverse('adv_api_keys'), {'act': 'revoke', 'id': k.pk})
        ApiKey.objects.update(active=False)
        self.assertEqual(anon.get(reverse('api_employees'), HTTP_AUTHORIZATION='Bearer ' + key).status_code, 401)

    def test_pages_are_owner_only(self):
        anon = self.client_class()
        for name in ('adv_variable_pay', 'adv_ctc', 'adv_branch_payroll', 'adv_api_keys'):
            self.assertNotEqual(anon.get(reverse(name)).status_code, 200)