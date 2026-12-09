"""Payroll fixes: ESI contribution period, employer PF/ESI rates, calculation explanation, statutory coverage and the settings centre."""
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, path, reverse
from django.utils import timezone

from .models import Employee, PayrollRun, PayrollRunLine
from .permissions import company_owner_required

D0 = Decimal('0')
CENT = Decimal('0.01')


def q2(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ ESI contribution period
def esi_period_start(day):
    """ESI contribution periods are April-September and October-March."""
    if 4 <= day.month <= 9:
        return datetime.date(day.year, 4, 1)
    if day.month >= 10:
        return datetime.date(day.year, 10, 1)
    return datetime.date(day.year - 1, 10, 1)


def esi_continues(employee, run, period):
    """True when ESI was already taken from this employee earlier in the same contribution period.
    Such an employee stays covered until the period ends, even if the wage has gone above the ESI limit."""
    from .payroll_engine import parse_month
    start = esi_period_start(period[1])
    earlier = (PayrollRunLine.objects.filter(employee=employee, esi__gt=0, payroll_run__status__in=('APPROVED', 'RELEASED'))
               .exclude(payroll_run=run).select_related('payroll_run'))
    for line in earlier:
        p = parse_month(line.payroll_run.month)
        if p and start <= p[0] and p[1] < period[0]:
            return True
    return False


# ------------------------------------------------------------------ employer PF / ESI for the accounts
def employer_share_rates(company, run=None):
    """(employee PF %, employee ESI %, employer PF %, employer ESI %).
    A percentage that was never set (0) uses the statutory rate in force, so the employer cost is not left out of the journal."""
    from .models import CompanySettings
    from .accounting_models import AccountingSettings
    from .payroll_engine import parse_month
    from .statutory_rules import value_on
    p = parse_month(run.month) if run is not None else None
    day = p[1] if p else timezone.localdate()
    cs = CompanySettings.objects.filter(company=company).first()
    acc = AccountingSettings.objects.filter(company=company).first()
    base_pf = Decimal(cs.pf_percentage) if cs and cs.pf_percentage else value_on('PF_EE_PCT', day)
    base_esi = Decimal(cs.esi_percentage) if cs and cs.esi_percentage else value_on('ESI_EE_PCT', day)
    emp_pf = Decimal(acc.employer_pf_percent) if acc and acc.employer_pf_percent else value_on('PF_ER_PCT', day)
    emp_esi = Decimal(acc.employer_esi_percent) if acc and acc.employer_esi_percent else value_on('ESI_ER_PCT', day)
    return base_pf, base_esi, emp_pf, emp_esi


# ------------------------------------------------------------------ page helper
def _nav():
    return [('Settings centre', reverse('fx_settings_centre')), ('Explain a payslip', reverse('fx_explain_list')), ('Statutory coverage', reverse('fx_coverage'))]


def _page(request, title, subtitle, **ctx):
    base = {'title': title, 'subtitle': subtitle, 'nav': _nav(), 'forms': [], 'tables': [], 'downloads': [], 'alerts': []}
    base.update(ctx)
    return render(request, 'statutory2/page.html', base)


# ------------------------------------------------------------------ calculation explanation
def explain_line(line):
    """Every figure of one payslip with the rule behind it. PF, ESI, PT and TDS are worked out again from the rules and compared with the saved figure."""
    from .payroll_engine import _company_rates, monthly_tds, pf_wage_for_month, tax_year_for_period
    from .pay_cycle_calc import period_for_run
    from .payroll_extras import professional_tax_for
    from .salary_history import salary_for_period
    from .statutory_rules import esi_limit_on

    emp, run = line.employee, line.payroll_run
    period = period_for_run(run)
    rows = []

    def add(step, how, stored, again=None, tolerance=Decimal('1')):
        if again is None:
            status = ''
        else:
            status = 'OK' if abs(Decimal(stored) - Decimal(again)) <= tolerance else 'CHECK'
        rows.append([step, how, Decimal(stored), '' if again is None else Decimal(again), status])

    gross = Decimal(line.gross_salary or 0)
    earned = Decimal(line.total_earnings) - Decimal(line.arrears) - Decimal(line.reimbursements) - Decimal(line.other_earnings)
    factor = (earned / gross) if gross else Decimal('1')
    add('Gross salary', f'Salary structure in force for the period. {line.days_in_month} days in the month.', gross)
    add('Loss of pay', f'{line.lop_days} day(s) of {line.days_in_month}: gross / days x LOP days.', line.lop_amount)
    add('Earned gross', 'Gross less loss of pay (and any days before joining or after exit).', earned)
    add('Arrears, reimbursements and other earnings', 'Arrears, approved claims, variable pay, overtime and other pay items added this month.',
        Decimal(line.arrears) + Decimal(line.reimbursements) + Decimal(line.other_earnings))
    add('Total earnings', 'Earned gross + arrears + reimbursements + other earnings.', line.total_earnings)

    pf_again = esi_again = pt_again = tds_again = None
    pf_how = esi_how = pt_how = tds_how = 'Period not known, so this figure cannot be worked out again.'
    if period:
        try:
            ss = salary_for_period(emp, period)
            pf_rate, esi_rate = _company_rates(emp.company, period[1])
            wages = pf_wage_for_month(ss.basic, period[0], period[1]) * factor
            pf_again = q2(wages * pf_rate)
            pf_how = (f'PF wages = basic Rs {Decimal(ss.basic):,.2f} capped at the wage ceiling of each day, x pay factor {factor:.4f} = Rs {q2(wages):,.2f}. '
                      f'PF = {pf_rate * 100:g}% of that.')
            limit = esi_limit_on(period[1])
            covered = gross <= limit
            reason = f'gross Rs {gross:,.2f} is within the ESI limit Rs {limit:,.0f}' if covered else f'gross Rs {gross:,.2f} is above the ESI limit Rs {limit:,.0f}'
            if not covered and esi_continues(emp, run, period):
                covered, reason = True, reason + ', but ESI was taken earlier in this contribution period, so cover continues until it ends'
            esi_again = q2(earned * esi_rate) if covered else D0
            esi_how = f'ESI applies: {reason}. ESI = {esi_rate * 100:g}% of earned gross.' if covered else f'No ESI: {reason}.'
            pt_again = q2(professional_tax_for(emp.company, earned, period, employee=emp))
            pt_how = 'State slab for the employee work state, as in force on the last day of the period (Statutory Rates / State PT slabs).'
            year = tax_year_for_period(period)
            tds_again = q2(monthly_tds(gross * 12, year))
            tds_how = (f'New regime, tax year {year}: yearly pay Rs {gross * 12:,.2f} (gross x 12), less standard deduction, slab tax and rebate, divided by 12. '
                       'Investment declarations are not used yet. Taxable variable pay, if any, raises the saved figure.')
        except Exception as exc:                                        # an explanation page must never break
            pf_how = esi_how = pt_how = tds_how = f'Could not work this out again ({type(exc).__name__}).'
    add('PF (employee)', pf_how, line.pf, pf_again)
    add('ESI (employee)', esi_how, line.esi, esi_again)
    add('Professional tax', pt_how, line.professional_tax, pt_again)
    add('Income tax (TDS)', tds_how, line.tds, tds_again, tolerance=Decimal('1'))
    add('Loan and advance recovery', 'EMI of active loans and advances, never more than the balance left.', Decimal(line.loan_deduction) + Decimal(line.advance_deduction))
    add('Insurance and other deductions', 'Insurance premium and other recurring deductions set up by HR.', Decimal(line.insurance_deduction) + Decimal(line.other_deductions))
    add('Total deductions', 'Sum of all deductions above.', line.total_deductions)
    net_note = 'Total earnings less total deductions.'
    if Decimal(line.net_pay) < 0:
        net_note = 'NEGATIVE: the deductions are more than the earnings. This payslip cannot be validated until the deductions are fixed.'
    add('Net pay', net_note, line.net_pay)
    rows[-1][4] = 'PROBLEM' if Decimal(line.net_pay) < 0 else ''
    return rows


@company_owner_required
def explain_list(request):
    company = request.user.company
    runs = list(PayrollRun.objects.filter(company=company).order_by('-id')[:36])
    chosen = next((r for r in runs if str(r.pk) == request.GET.get('run', '')), runs[0] if runs else None)
    forms = [{'title': 'Payroll run', 'method': 'get', 'button': 'Show', 'fields': [{'label': 'Run', 'name': 'run', 'options': [(r.pk, f'{r.month} ({r.get_status_display()})') for r in runs]}]}]
    rows = []
    if chosen:
        for l in PayrollRunLine.objects.filter(payroll_run=chosen, employee__company=company).select_related('employee').order_by('employee__employee_code'):
            rows.append([l.employee.employee_code, l.employee.full_name, l.total_earnings, l.total_deductions, l.net_pay,
                         {'href': reverse('fx_explain', args=[l.pk]), 'label': 'Explain'}])
    return _page(request, 'Explain a payslip', 'Pick a payroll run, then open any employee to see how every figure was worked out.', forms=forms,
                 tables=[{'title': chosen.month if chosen else 'No payroll run yet', 'headers': ['Code', 'Employee', 'Earnings', 'Deductions', 'Net pay', ''], 'rows': rows}])


@company_owner_required
def explain(request, pk):
    line = get_object_or_404(PayrollRunLine.objects.select_related('employee', 'payroll_run'), pk=pk, employee__company=request.user.company)
    rows = explain_line(line)
    alerts = []
    if any(r[4] == 'CHECK' for r in rows):
        alerts.append(('Medium', 'Payslip', 'At least one figure is different from what the rules give today. Reprocess the run, or check whether a rule or the salary changed after the run was made.'))
    if any(r[4] == 'PROBLEM' for r in rows):
        alerts.append(('High', 'Net pay', 'Net pay is negative. Fix the deductions (loan, insurance, pay items) and reprocess.'))
    return _page(request, f'{line.employee.full_name} ({line.employee.employee_code}) - {line.payroll_run.month}',
                 'Each figure with the rule behind it. "Worked out again" is calculated fresh from the rules, to compare with the saved figure.',
                 alerts=alerts, tables=[{'title': 'Calculation', 'headers': ['Item', 'How it is worked out', 'Saved (Rs)', 'Worked out again (Rs)', 'Check'], 'rows': rows}])


# ------------------------------------------------------------------ statutory coverage
@company_owner_required
def coverage(request):
    from .models_statutory2 import CompanyStatutory, EmployeeStatutory, StatePTSlab
    from .statutory_rules import PCT_DEFAULTS, saved_value_on, value_on
    from .payroll_engine import pf_ceiling_on
    company = request.user.company
    today = timezone.localdate()
    states = {}
    cs = CompanyStatutory.objects.filter(company=company).first()
    if cs and cs.state.strip():
        states[cs.state.strip().lower()] = [cs.state.strip(), 0]
    for emp_state in EmployeeStatutory.objects.filter(employee__company=company).exclude(state='').values_list('state', flat=True):
        key = emp_state.strip().lower()
        states.setdefault(key, [emp_state.strip(), 0])[1] += 1
    pt_rows, gaps = [], []
    for key, (name, n) in sorted(states.items()):
        slabs = StatePTSlab.objects.filter(company=company, state__iexact=name, effective_from__lte=today)
        latest = slabs.order_by('-effective_from').values_list('effective_from', flat=True).first()
        if latest is None:
            pt_rows.append([name, n or '(company state)', 'No slab', '', 'Add the slabs on the State PT page'])
            gaps.append(name)
        else:
            pt_rows.append([name, n or '(company state)', 'Slabs found', latest.strftime('%d %b %Y'), 'OK'])
    if not states:
        gaps.append('no work state set')
    rule_rows = [['PF wage ceiling', f'Rs {pf_ceiling_on(today):,.0f}', 'Dated rule table']]
    for kind in ('PF_EE_PCT', 'PF_ER_PCT', 'ESI_EE_PCT', 'ESI_ER_PCT', 'EDLI_PCT', 'EPF_ADM_PCT'):
        src = 'Saved by you in Statutory Rates' if saved_value_on(kind, today) is not None else 'Built-in standard value'
        rule_rows.append([kind.replace('_PCT', '').replace('_', ' '), f'{value_on(kind, today):g}%', src])
    rule_rows.append(['ESI wage limit', f'Rs {value_on("ESI_LIMIT", today):,.0f}', 'Saved by you in Statutory Rates' if saved_value_on('ESI_LIMIT', today) is not None else 'Built-in standard value'])
    alerts = [('Medium', 'Professional tax', f'Slabs are missing for: {", ".join(gaps)}. Payroll will use the older company slabs, or no PT.')] if gaps else []
    return _page(request, 'Statutory coverage', 'Which states have professional tax slabs, and which statutory rate is in force today. Have your accountant confirm every row before live filing.',
                 alerts=alerts, tables=[{'title': 'Professional tax by work state', 'headers': ['State', 'Employees', 'Slabs', 'Latest slab from', 'Status'], 'rows': pt_rows},
                                        {'title': 'Rates in force today', 'headers': ['Rule', 'Value', 'Source'], 'rows': rule_rows}])


# ------------------------------------------------------------------ settings centre
CENTRE = [
    ('Company and payroll', [('settings', 'Company settings', 'Company details, PF and ESI percentages'), ('pay_cycles', 'Pay cycles', 'Monthly, weekly and other cycles'),
                             ('hr_pay_components', 'Pay components', 'Allowances and deductions set by HR'), ('sm_components', 'Salary components', 'Earning and deduction heads'),
                             ('module_salary_component_master', 'Salary component master', 'Master list of components'), ('org_branches', 'Branches', 'Branch master')]),
    ('Attendance', [('ac_policy', 'Attendance rules', 'Late, half-day, overtime rules'), ('ac_calendar', 'Working calendar', 'Holidays and week-offs'), ('hr_shifts', 'Shifts', 'Shift timings')]),
    ('Leave', [('ac_leave_policy', 'Leave policy', 'Days, accrual, carry forward, encashment'), ('led_leave_ledger', 'Leave ledger', 'Every credit and use of leave')]),
    ('Statutory rules', [('stat_center', 'Statutory centre', 'PF, ESI, PT, TDS, LWF'), ('statutory_rules', 'Statutory rates', 'Dated rates and ceilings'),
                         ('stat_state_rates', 'State PT, LWF and minimum wages', 'State-wise rates'), ('hr_professional_tax', 'Professional tax slabs', 'Company slabs'),
                         ('stat_gratuity', 'Gratuity', 'Gratuity rules'), ('stat_bonus', 'Bonus', 'Bonus rules'), ('fx_coverage', 'Statutory coverage', 'What is set up and what is missing')]),
    ('Approvals', [('payroll_approval', 'Payroll approval', 'Validate, approve and release a run'), ('bank_approvals', 'Bank payment approvals', 'Approve payments'),
                   ('module_approvals', 'Approval settings', 'Who approves what')]),
    ('Notifications', [('module_notifications', 'Notification settings', 'Alerts and reminders'), ('notifications', 'My notifications', 'Inbox')]),
    ('Accounting', [('acc_mapping', 'Ledger mapping', 'Map payroll heads to ledgers'), ('acc_employer', 'Employer contributions', 'Employer PF and ESI for the journal'),
                    ('module_accounting_integration', 'Accounting integration', 'Journals, Tally export')]),
    ('Permissions', [('user_roles_permissions', 'Users and roles', 'Who can do what'), ('adv_api_keys', 'API keys', 'Access for other software')]),
]


@company_owner_required
def settings_centre(request):
    tables = []
    for title, items in CENTRE:
        rows = []
        for name, label, note in items:
            try:
                rows.append([label, note, {'href': reverse(name), 'label': 'Open'}])
            except NoReverseMatch:
                continue
        if rows:
            tables.append({'title': title, 'headers': ['Screen', 'What it does', ''], 'rows': rows})
    return _page(request, 'Settings centre', 'Every configuration screen in one place.', tables=tables)


urlpatterns = [
    path('hr/settings-centre/', settings_centre, name='fx_settings_centre'),
    path('hr/payroll-explain/', explain_list, name='fx_explain_list'),
    path('hr/payroll-explain/<int:pk>/', explain, name='fx_explain'),
    path('hr/statutory-coverage/', coverage, name='fx_coverage'),
]
