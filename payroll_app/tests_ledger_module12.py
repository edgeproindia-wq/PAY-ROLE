import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .attendance_models import LeaveEncashment, LeavePolicy
from .models import LeaveRequest, PayrollRun, PayrollRunLine, SalaryStructure
from .models_ledger import LeaveLedgerEntry, PayrollDetail
from .tests import make_company, make_user, make_employee
from .tests_company_isolation import make_released_run

YEAR = datetime.date.today().year


class Base(TestCase):
    def setUp(self):
        self.company = make_company('Led12 Co')
        self.owner = make_user('led12owner', 'COMPANY_OWNER', self.company)
        self.emp = make_employee(self.company, 'L12001')
        self.client.force_login(self.owner)

    def bal(self, lt='CASUAL'):
        from .ledger_module import balances, _closing
        return _closing(balances(self.company, YEAR)[self.emp.pk][lt])

    def leave(self, days=2, lt='CASUAL', status='APPROVED', month=3):
        d = datetime.date(YEAR, month, 3)
        return LeaveRequest.objects.create(employee=self.emp, leave_type=lt, from_date=d, to_date=d + datetime.timedelta(days=days - 1), status=status)


class LedgerTests(Base):
    def test_default_credit_and_usage(self):
        self.leave(2)
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        self.assertEqual(self.bal(), Decimal('10.0'))             # 12 default days - 2 taken
        self.assertEqual(LeaveLedgerEntry.objects.filter(employee=self.emp, kind='USED').count(), 1)

    def test_pending_leave_not_counted_and_approval_updates_ledger(self):
        lv = self.leave(2, status='PENDING')
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        self.assertEqual(self.bal(), Decimal('12.0'))
        lv.status = 'APPROVED'
        lv.save()
        self.assertEqual(self.bal(), Decimal('10.0'))
        lv.status = 'CANCELLED'
        lv.save()
        self.assertEqual(self.bal(), Decimal('12.0'))

    def test_policy_monthly_carry_and_encash(self):
        LeavePolicy.objects.create(company=self.company, leave_type='EARNED', annual_days=Decimal('18'), accrual='MONTHLY', carry_forward_max=Decimal('5'),
                                   encashable=True, max_encash_days=Decimal('5'))
        LeaveRequest.objects.create(employee=self.emp, leave_type='EARNED', from_date=datetime.date(YEAR - 1, 5, 5), to_date=datetime.date(YEAR - 1, 5, 6), status='APPROVED')
        LeaveEncashment.objects.create(company=self.company, employee=self.emp, leave_type='EARNED', days=Decimal('2'), year=YEAR, status='APPROVED')
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        today = datetime.date.today()
        credit = LeaveLedgerEntry.objects.filter(employee=self.emp, leave_type='EARNED', kind='CREDIT')
        self.assertEqual(sum(e.days for e in credit), (Decimal('18') * today.month / 12).quantize(Decimal('0.1'), rounding='ROUND_HALF_UP'))
        self.assertEqual(LeaveLedgerEntry.objects.get(employee=self.emp, leave_type='EARNED', kind='CARRY').days, Decimal('5.0'))
        self.assertEqual(LeaveLedgerEntry.objects.get(employee=self.emp, kind='ENCASH').days, Decimal('-2.0'))

    def test_agrees_with_existing_balance_rules(self):
        from .leave import leave_balance
        LeavePolicy.objects.create(company=self.company, leave_type='CASUAL', annual_days=Decimal('10'), accrual='YEARLY', carry_forward_max=Decimal('3'))
        self.leave(2)
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        self.assertEqual(self.bal('CASUAL'), Decimal(leave_balance(self.emp, YEAR)['CASUAL']['remaining']))

    def test_opening_balance_adjustment_and_rebuild_keeps_them(self):
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        self.client.post(reverse('led_leave_ledger'), {'act': 'manual', 'year': YEAR, 'employee': self.emp.pk, 'leave_type': 'CASUAL', 'kind': 'OPENING',
                                                        'days': '4', 'date': f'{YEAR}-01-01'})
        self.client.post(reverse('led_leave_ledger'), {'act': 'manual', 'year': YEAR, 'employee': self.emp.pk, 'leave_type': 'CASUAL', 'kind': 'ADJUST',
                                                        'days': '-1', 'date': f'{YEAR}-02-01'})
        self.assertEqual(self.bal(), Decimal('15.0'))
        self.client.post(reverse('led_leave_ledger'), {'act': 'rebuild', 'year': YEAR})
        self.assertEqual(self.bal(), Decimal('15.0'))

    def test_bad_manual_entries_saved_nothing(self):
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        n = LeaveLedgerEntry.objects.count()
        for bad in ({'days': 'x'}, {'days': '0'}, {'date': 'nope'}, {'date': f'{YEAR - 1}-01-01'}, {'leave_type': 'ZZ'}, {'kind': 'USED'}, {'kind': 'OPENING', 'days': '-2'}):
            data = {'act': 'manual', 'year': YEAR, 'employee': self.emp.pk, 'leave_type': 'CASUAL', 'kind': 'ADJUST', 'days': '1', 'date': f'{YEAR}-02-01'}
            data.update(bad)
            self.client.post(reverse('led_leave_ledger'), data)
        self.assertEqual(LeaveLedgerEntry.objects.count(), n)

    def test_other_company_isolated(self):
        self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        other_c = make_company('Other Led')
        make_employee(other_c, 'O1', 'o1@example.com')
        self.client.force_login(make_user('led12other', 'COMPANY_OWNER', other_c))
        r = self.client.get(reverse('led_leave_ledger'), {'year': YEAR})
        self.assertNotContains(r, 'L12001')
        self.client.post(reverse('led_leave_ledger'), {'act': 'manual', 'year': YEAR, 'employee': self.emp.pk, 'leave_type': 'CASUAL', 'kind': 'OPENING', 'days': '5', 'date': f'{YEAR}-01-01'})
        self.assertFalse(LeaveLedgerEntry.objects.filter(kind='OPENING').exists())

    def test_report_and_page_render(self):
        self.leave(1)
        self.assertContains(self.client.get(reverse('rep_leave_ledger')), 'L12001')
        self.assertContains(self.client.get(reverse('led_leave_ledger'), {'year': YEAR, 'employee': self.emp.pk}), 'Transactions - L12001')
        self.assertEqual(self.client.get(reverse('rep_leave_ledger'), {'export': 'csv'}).status_code, 200)


class DetailTests(Base):
    def test_rows_add_up_to_totals_on_save(self):
        run, line = make_released_run(self.company, self.emp, 'PS12')
        d = PayrollDetail.objects.filter(line=line)
        self.assertEqual(sum(x.amount for x in d.filter(kind='E')), line.total_earnings)
        self.assertEqual(sum(x.amount for x in d.filter(kind='D')), line.total_deductions)

    def test_engine_run_creates_detail_rows_incl_variable_pay(self):
        from .models import Employee
        from .models_advanced import VariablePay
        from .payroll_engine import build_run_lines
        SalaryStructure.objects.update_or_create(employee=self.emp, defaults={'basic': Decimal('20000'), 'hra': Decimal('8000'), 'conveyance': 0, 'special_allowance': 0})
        VariablePay.objects.create(company=self.company, employee=self.emp, pay_month=datetime.date(2026, 8, 1), amount=Decimal('5000'), status='APPROVED')
        run = PayrollRun.objects.create(company=self.company, month='August 2026', status='DRAFT')
        build_run_lines(run, Employee.objects.filter(pk=self.emp.pk))
        line = PayrollRunLine.objects.get(payroll_run=run)
        d = PayrollDetail.objects.filter(line=line)
        self.assertEqual(sum(x.amount for x in d.filter(kind='E')), line.total_earnings)
        self.assertEqual(sum(x.amount for x in d.filter(kind='D')), line.total_deductions)
        self.assertEqual(d.get(code='VARIABLE').amount, Decimal('5000.00'))
        self.assertTrue(d.filter(code='BASIC').exists())

    def test_reprocess_replaces_rows_not_doubles(self):
        from .models import Employee
        from .payroll_engine import build_run_lines, release_claims
        SalaryStructure.objects.update_or_create(employee=self.emp, defaults={'basic': Decimal('20000'), 'hra': Decimal('8000'), 'conveyance': 0, 'special_allowance': 0})
        run = PayrollRun.objects.create(company=self.company, month='August 2026', status='DRAFT')
        qs = Employee.objects.filter(pk=self.emp.pk)
        build_run_lines(run, qs)
        n = PayrollDetail.objects.count()
        release_claims(run, qs)
        build_run_lines(run, qs)
        self.assertEqual(PayrollDetail.objects.count(), n)

    def test_payment_status_save_does_not_rewrite(self):
        run, line = make_released_run(self.company, self.emp, 'PS12')
        ids = set(PayrollDetail.objects.filter(line=line).values_list('pk', flat=True))
        line.payment_status = 'SUCCESS'
        line.save(update_fields=['payment_status'])
        self.assertEqual(ids, set(PayrollDetail.objects.filter(line=line).values_list('pk', flat=True)))

    def test_report_backfills_old_lines_and_exports(self):
        run, line = make_released_run(self.company, self.emp, 'PS12')
        PayrollDetail.objects.all().delete()
        r = self.client.get(reverse('rep_pay_head_detail'), {'run': run.pk})
        self.assertContains(r, 'Basic')
        self.assertTrue(PayrollDetail.objects.filter(line=line).exists())
        self.assertEqual(self.client.get(reverse('rep_pay_head_detail'), {'run': run.pk, 'export': 'xlsx'}).status_code, 200)

    def test_new_report_is_company_scoped(self):
        run, line = make_released_run(self.company, self.emp, 'PS12')
        other_c = make_company('Other Det')
        self.client.force_login(make_user('det12other', 'COMPANY_OWNER', other_c))
        r = self.client.get(reverse('rep_pay_head_detail'), {'run': run.pk})
        self.assertNotContains(r, 'L12001')