import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import ArrearsRecord, FullFinalSettlement, PayrollRun, PayrollRunLine, SalaryStructure
from .models_phase4 import PayComponent
from .payroll_engine import calculate_line, parse_month
from .salary_calc import compute_breakup, safe_eval
from .salary_history_models import SalaryRevision
from .salary_mgmt import seed_defaults, template_lines
from .salary_mgmt_models import SalaryAssignment, SalaryComponent, SalaryTemplate, SalaryTemplateLine
from .tests_audit import company, employee, user

D = Decimal


class CalcTests(TestCase):
    def setUp(self):
        self.c1 = company('Acme')
        seed_defaults(self.c1)
        self.t = SalaryTemplate.objects.get(company=self.c1)

    def test_formula_is_safe(self):
        self.assertEqual(safe_eval('BASIC * 0.5 + 500', {'BASIC': D('1000')}), D('1000.0'))
        for bad in ("__import__('os')", 'BASIC ** 2', 'abs(1)', '1 if 1 else 2', 'X + 1', '1 / 0'):
            with self.assertRaises(ValueError):
                safe_eval(bad, {'BASIC': D('1000')})

    def test_default_template_adds_up_to_ctc(self):
        b = compute_breakup(self.c1, template_lines(self.t), D('50000'))
        self.assertTrue(b['ok'], b['errors'])
        by = {e['code']: e['amount'] for e in b['earnings']}
        self.assertEqual(by['BASIC'], D('20000.00'))
        self.assertEqual(by['HRA'], D('10000.00'))
        employer = sum(e['amount'] for e in b['employer'])
        self.assertEqual(b['gross'] + employer, D('50000.00'))
        self.assertEqual(sum(by.values()), b['gross'])                      # Special Allowance is the balance
        self.assertEqual(b['structure']['special_allowance'], by['SPECIAL'])
        self.assertEqual([e['code'] for e in b['extras']], ['MEDICAL'])
        self.assertEqual({e['code']: e['amount'] for e in b['employer']}['ER_ESI'], D('0'))   # gross is above the ESI limit

    def test_esi_applies_for_a_low_ctc(self):
        b = compute_breakup(self.c1, template_lines(self.t), D('20000'))
        er = {e['code']: e['amount'] for e in b['employer']}
        self.assertGreater(er['ER_ESI'], 0)
        self.assertEqual(b['gross'] + sum(er.values()), D('20000.00'))

    def test_bad_templates_are_reported(self):
        lines = template_lines(self.t)
        for l in lines:
            if l['code'] == 'BASIC':
                l['calc_type'] = 'PERCENT_GROSS'
        self.assertFalse(compute_breakup(self.c1, lines, D('50000'))['ok'])
        lines = [l for l in template_lines(self.t) if l['code'] != 'BASIC']
        self.assertFalse(compute_breakup(self.c1, lines, D('50000'))['ok'])
        big = template_lines(self.t)
        for l in big:
            if l['code'] == 'CONVEYANCE':
                l['value'] = D('999999')
        b = compute_breakup(self.c1, big, D('50000'))
        self.assertFalse(b['ok'])
        self.assertTrue(any('negative' in e for e in b['errors']))

    def test_formula_and_variable_and_employer_lines(self):
        extra = SalaryComponent.objects.create(company=self.c1, code='GRAT', name='Gratuity', kind='EMPLOYER', calc_type='PERCENT_BASIC', value=D('4.81'))
        var = SalaryComponent.objects.create(company=self.c1, code='BONUS', name='Bonus', kind='EARNING', nature='VARIABLE', calc_type='PERCENT_CTC', value=D('5'))
        fm = SalaryComponent.objects.create(company=self.c1, code='PERF', name='Perf allowance', kind='EARNING', calc_type='FORMULA', formula='BASIC * 0.1 + 100')
        for c in (extra, var, fm):
            SalaryTemplateLine.objects.create(template=self.t, component=c, calc_type=c.calc_type, value=c.value, formula=c.formula)
        b = compute_breakup(self.c1, template_lines(self.t), D('100000'))
        self.assertTrue(b['ok'], b['errors'])
        by = {e['code']: e['amount'] for e in b['earnings']}
        self.assertEqual(by['PERF'], D('4100.00'))                           # basic is 40000
        self.assertEqual({e['code']: e['amount'] for e in b['employer']}['GRAT'], D('1924.00'))
        self.assertEqual(b['variable'][0]['amount'], D('5000.00'))
        total = b['gross'] + sum(e['amount'] for e in b['employer']) + sum(e['amount'] for e in b['variable'])
        self.assertEqual(total, D('100000.00'))
        self.assertNotIn('BONUS', by)                                         # variable pay is not in the monthly gross


class Base(TestCase):
    def setUp(self):
        self.c1, self.c2 = company('Acme'), company('Beta')
        self.owner = user('own', 'COMPANY_OWNER', self.c1)
        self.owner2 = user('own2', 'COMPANY_OWNER', self.c2)
        self.e1 = employee(self.c1, 'A1', 'a1@ex.com', login='emp1')
        self.b1 = employee(self.c2, 'B1', 'b1@ex.com')
        self.client.force_login(self.owner)
        seed_defaults(self.c1)
        seed_defaults(self.c2)
        self.t = SalaryTemplate.objects.get(company=self.c1)

    def apply(self, ctc='50000', eff='2026-09-01', **kw):
        data = {'employee': self.e1.pk, 'template': self.t.pk, 'amount': ctc, 'per': 'monthly', 'effective_from': eff, 'do': 'apply'}
        data.update(kw)
        return self.client.post(reverse('sm_assign'), data)


class PageTests(Base):
    def test_every_page_opens(self):
        self.apply()
        for name in ('sm_components', 'sm_templates', 'sm_assign', 'sm_increment', 'sm_ctc', 'sm_ctc_annual', 'sm_breakup', 'sm_gross', 'sm_employer', 'sm_net'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse('sm_template_edit', args=[self.t.pk]), {'ctc': '600000', 'per': 'annual'}).status_code, 200)
        self.assertContains(self.client.get(reverse('sm_breakup'), {'employee': self.e1.pk}), 'Cost to company')

    def test_employee_and_other_company_blocked(self):
        self.client.force_login(self.e1.user)
        self.assertIn(self.client.get(reverse('sm_components')).status_code, (302, 403))
        self.client.force_login(self.owner2)
        self.assertEqual(self.client.get(reverse('sm_template_edit', args=[self.t.pk])).status_code, 404)
        r = self.client.post(reverse('sm_assign'), {'employee': self.e1.pk, 'template': self.t.pk, 'amount': '50000', 'effective_from': '2026-09-01', 'do': 'apply'})
        self.assertEqual(SalaryRevision.objects.filter(employee=self.e1).count(), 0)

    def test_ctc_pages_list_only_own_company(self):
        self.apply()
        SalaryStructure.objects.create(employee=self.b1, basic=10000)
        r = self.client.get(reverse('sm_ctc'))
        self.assertContains(r, 'A1 Emp')
        self.assertNotContains(r, 'B1 Emp')


class ComponentTests(Base):
    def test_add_edit_duplicate_and_delete_rules(self):
        url = reverse('sm_components')
        base = {'action': 'add', 'code': 'bonus2', 'name': 'Festival bonus', 'kind': 'EARNING', 'nature': 'VARIABLE', 'calc_type': 'FIXED', 'value': '500', 'taxable': 'on'}
        self.client.post(url, base)
        comp = SalaryComponent.objects.get(company=self.c1, code='BONUS2')
        self.client.post(url, base)                                            # same code again
        self.assertEqual(SalaryComponent.objects.filter(company=self.c1, code='BONUS2').count(), 1)
        self.client.post(url, dict(base, code='BAD CODE'))
        self.assertFalse(SalaryComponent.objects.filter(name='Festival bonus', company=self.c1).exclude(pk=comp.pk).exists())
        self.client.post(url, dict(base, action='add', code='X1', calc_type='FORMULA', formula='__import__("os")'))
        self.assertFalse(SalaryComponent.objects.filter(company=self.c1, code='X1').exists())
        self.client.post(url, dict(base, action='edit', pk=comp.pk, value='750'))
        comp.refresh_from_db()
        self.assertEqual(comp.value, D('750'))
        system = SalaryComponent.objects.get(company=self.c1, code='BASIC')
        self.client.post(url, {'action': 'delete', 'pk': system.pk})
        self.assertTrue(SalaryComponent.objects.filter(pk=system.pk).exists())
        self.client.post(url, {'action': 'delete', 'pk': comp.pk})
        self.assertFalse(SalaryComponent.objects.filter(pk=comp.pk).exists())
        other = SalaryComponent.objects.get(company=self.c2, code='HRA')
        self.client.post(url, {'action': 'toggle', 'pk': other.pk})
        other.refresh_from_db()
        self.assertTrue(other.is_active)                                       # another company's component is untouched

    def test_all_16_standard_components_exist(self):
        codes = set(SalaryComponent.objects.filter(company=self.c1).values_list('code', flat=True))
        for c in ('BASIC', 'HRA', 'CONVEYANCE', 'SPECIAL', 'MEDICAL', 'SHIFT', 'OVERTIME', 'INCENTIVE', 'EPF', 'PT', 'ESI', 'TDS', 'LOP', 'ADVANCE', 'OTHERDED', 'RECOVERY'):
            self.assertIn(c, codes)


class TemplateTests(Base):
    def test_create_edit_lines_copy_delete(self):
        r = self.client.post(reverse('sm_templates'), {'action': 'add', 'name': 'Trainee'})
        t = SalaryTemplate.objects.get(company=self.c1, name='Trainee')
        self.assertRedirects(r, reverse('sm_template_edit', args=[t.pk]))
        basic = SalaryComponent.objects.get(company=self.c1, code='BASIC')
        edit = reverse('sm_template_edit', args=[t.pk])
        self.client.post(edit, {'action': 'add_line', 'component': basic.pk, 'calc_type': 'PERCENT_CTC', 'value': '50'})
        self.client.post(edit, {'action': 'add_line', 'component': basic.pk, 'calc_type': 'PERCENT_CTC', 'value': '50'})
        self.assertEqual(t.lines.count(), 1)
        auto = SalaryComponent.objects.get(company=self.c1, code='TDS')
        self.client.post(edit, {'action': 'add_line', 'component': auto.pk, 'calc_type': 'FIXED', 'value': '1'})
        self.assertEqual(t.lines.count(), 1)                                   # payroll-calculated items do not go in a template
        line = t.lines.get()
        self.client.post(edit, {'action': 'save_line', 'line': line.pk, 'calc_type': 'PERCENT_CTC', 'value': '60'})
        line.refresh_from_db()
        self.assertEqual(line.value, D('60'))
        self.client.post(edit, {'action': 'save_line', 'line': line.pk, 'calc_type': 'PERCENT_CTC', 'value': '160'})
        line.refresh_from_db()
        self.assertEqual(line.value, D('60'))                                  # over 100 % rejected
        self.client.post(reverse('sm_templates'), {'action': 'copy', 'pk': t.pk})
        self.assertTrue(SalaryTemplate.objects.filter(company=self.c1, name='Trainee (copy)').exists())
        self.client.post(reverse('sm_templates'), {'action': 'delete', 'pk': t.pk})
        self.assertFalse(SalaryTemplate.objects.filter(pk=t.pk).exists())


class RevisionTests(Base):
    def test_apply_saves_salary_extras_and_ctc(self):
        self.apply('50000', '2026-09-01')
        rev = SalaryRevision.objects.get(employee=self.e1, effective_from=datetime.date(2026, 9, 1))
        self.assertEqual((rev.basic, rev.hra, rev.conveyance), (D('20000.00'), D('10000.00'), D('1600.00')))
        a = SalaryAssignment.objects.get(employee=self.e1)
        self.assertEqual(a.ctc_monthly, D('50000.00'))
        pc = PayComponent.objects.get(employee=self.e1, name='Medical Allowance')
        self.assertEqual((pc.amount, pc.effective_from), (D('1250.00'), datetime.date(2026, 9, 1)))
        self.apply('60000', '2026-10-01')                                     # a revision closes the old pay item and opens a new one
        pcs = PayComponent.objects.filter(employee=self.e1, name='Medical Allowance').order_by('effective_from')
        self.assertEqual(pcs.count(), 2)
        self.assertEqual(pcs[0].effective_to, datetime.date(2026, 9, 30))
        self.apply('65000', '2026-10-01')                                     # same month again replaces, no duplicate
        self.assertEqual(SalaryRevision.objects.filter(employee=self.e1, effective_from=datetime.date(2026, 10, 1)).count(), 1)
        self.assertEqual(PayComponent.objects.filter(employee=self.e1, name='Medical Allowance').count(), 2)

    def test_annual_ctc_and_validation(self):
        self.apply('600000', '2026-09-01', per='annual')
        self.assertEqual(SalaryAssignment.objects.get(employee=self.e1).ctc_monthly, D('50000.00'))
        self.apply('50000', '2026-09-15', **{})                                # not the 1st
        self.assertEqual(SalaryRevision.objects.filter(employee=self.e1, effective_from=datetime.date(2026, 9, 15)).count(), 0)
        self.apply('0', '2026-11-01')
        self.assertFalse(SalaryRevision.objects.filter(employee=self.e1, effective_from=datetime.date(2026, 11, 1)).exists())
        self.apply('50000', '2020-01-01')                                      # before the employee joined (2024-01-01)
        self.assertFalse(SalaryRevision.objects.filter(employee=self.e1, effective_from=datetime.date(2020, 1, 1)).exists())

    def test_preview_changes_nothing(self):
        r = self.client.post(reverse('sm_assign'), {'employee': self.e1.pk, 'template': self.t.pk, 'amount': '50000', 'per': 'monthly',
                                                    'effective_from': '2026-09-01', 'do': 'preview'})
        self.assertContains(r, 'Annual CTC')
        self.assertFalse(SalaryRevision.objects.filter(employee=self.e1).exists())

    def test_increment_percent(self):
        self.apply('50000', '2026-01-01')
        self.client.post(reverse('sm_increment'), {'employee': self.e1.pk, 'template': self.t.pk, 'percent': '10', 'effective_from': '2026-04-01', 'do': 'apply'})
        self.assertEqual(SalaryAssignment.objects.get(employee=self.e1, effective_from=datetime.date(2026, 4, 1)).ctc_monthly, D('55000.00'))

    def test_arrears_for_months_already_paid(self):
        self.apply('50000', '2026-01-01')
        run = PayrollRun.objects.create(company=self.c1, month='September 2026', status='RELEASED')
        PayrollRunLine.objects.create(payroll_run=run, employee=self.e1, basic=1, hra=0, conveyance=0, special_allowance=0, gross_salary=1,
                                      total_earnings=1, total_deductions=0, net_pay=1)
        old = D(SalaryRevision.objects.get(employee=self.e1, effective_from=datetime.date(2026, 1, 1)).gross_salary) + D('1250.00')
        self.apply('60000', '2026-09-01', arrears='on')
        rec = ArrearsRecord.objects.get(employee=self.e1)
        self.assertEqual(rec.months, 1)
        new = SalaryAssignment.objects.get(employee=self.e1, effective_from=datetime.date(2026, 9, 1)).gross_monthly
        self.assertEqual(rec.total_arrears, new - old)
        self.assertGreater(rec.total_arrears, 0)

    def test_no_arrears_unless_asked_or_nothing_paid(self):
        self.apply('50000', '2026-01-01')
        self.apply('60000', '2026-09-01', arrears='on')
        self.assertFalse(ArrearsRecord.objects.exists())


class ExitProrationTests(Base):
    def test_days_after_last_working_day_are_not_paid(self):
        SalaryStructure.objects.create(employee=self.e1, basic=30000, hra=0, conveyance=0, special_allowance=0)
        run = PayrollRun.objects.create(company=self.c1, month='September 2026')
        period = parse_month('September 2026')
        full = calculate_line(run, self.e1, period)
        self.assertEqual(full['total_earnings'], D('30000.00'))
        FullFinalSettlement.objects.create(employee=self.e1, last_working_day=datetime.date(2026, 9, 15))
        part = calculate_line(run, self.e1, period)
        self.assertEqual(part['total_earnings'], D('15000.00'))               # 15 of 30 days; the last working day itself is paid

    def test_last_day_of_month_pays_the_full_month(self):
        SalaryStructure.objects.create(employee=self.e1, basic=30000, hra=0, conveyance=0, special_allowance=0)
        FullFinalSettlement.objects.create(employee=self.e1, last_working_day=datetime.date(2026, 9, 30))
        run = PayrollRun.objects.create(company=self.c1, month='September 2026')
        self.assertEqual(calculate_line(run, self.e1, parse_month('September 2026'))['total_earnings'], D('30000.00'))
