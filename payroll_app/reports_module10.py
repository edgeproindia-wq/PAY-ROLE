"""Module 10: the reports that were missing or only partly there, and the payroll KPIs of the dashboard.
Registered into the same report registry as reports.py, so they get the same run picker, paging, CSV/Excel export and Export Centre entry."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from .models import Employee, PayrollRun, PayrollRunLine
from .reports import (REPORTS, report, run_lines, totals_of, employer_rates, employer_pf, employer_esi, _d, _pct, T, M, I, ZERO, CENT)

_ORIGINAL = {k: REPORTS[k]['func'] for k in ('branch-wise', 'pt', 'ff')}


def _states(company):
    from .statutory_phase2 import profiles_of, company_profile, state_of
    return profiles_of(company), company_profile(company), state_of


# ------------------------------------------------------------------ Salary Revision Report (increment history)
@report('salary-revision', 'Salary Revision Report', 'rep_salary_revision',
        'Increment history: every salary change with the date it starts, the old and new gross, and the increase.', needs=())
def r_salary_revision(c):
    from .salary_history_models import SalaryRevision
    cols = [('code', 'Code', T), ('name', 'Employee', T), ('from', 'Effective from', T), ('old', 'Previous gross', M), ('new', 'New gross', M),
            ('inc', 'Increase', M), ('pct', 'Increase %', M), ('note', 'Note', T)]
    rows = []
    by_emp = defaultdict(list)
    for r in SalaryRevision.objects.filter(employee__company=c['company']).select_related('employee').order_by('employee__employee_code', 'effective_from'):
        by_emp[r.employee_id].append(r)
    for revs in by_emp.values():
        prev = None
        for r in revs:
            if prev is not None:                       # the opening salary is not an increment, so it is not listed
                old, new = _d(prev.gross_salary), _d(r.gross_salary)
                rows.append({'code': r.employee.employee_code, 'name': r.employee.full_name, 'from': r.effective_from.isoformat(), 'old': old, 'new': new,
                             'inc': new - old, 'pct': (((new - old) * 100 / old).quantize(CENT, rounding=ROUND_HALF_UP) if old else ZERO), 'note': r.note})
            prev = r
    rows.sort(key=lambda x: (x['from'], x['code']), reverse=True)
    return cols, rows, totals_of(rows, ['inc']), ['The first salary of an employee is the opening salary, so only later changes are listed.']


# ------------------------------------------------------------------ PT Report: with the state
@report('pt', 'PT Report', 'rep_pt', 'Professional tax deducted from each employee, with the state it is paid to and a state-wise total.')
def r_pt(c):
    profiles, cs, state_of = _states(c['company'])
    cols = [('state', 'State', T), ('code', 'Code', T), ('name', 'Employee', T), ('earnings', 'Total earnings', M), ('pt', 'Professional tax', M)]
    rows = [{'state': state_of(l.employee, profiles, cs) or 'Not set', 'code': l.employee.employee_code, 'name': l.employee.full_name,
             'earnings': _d(l.total_earnings), 'pt': _d(l.professional_tax)} for l in run_lines(c['company'], c['run']) if _d(l.professional_tax)]
    rows.sort(key=lambda r: (r['state'], r['code']))
    sums = defaultdict(lambda: ZERO)
    for r in rows:
        sums[r['state']] += r['pt']
    notes = ['State-wise total: ' + '; '.join(f'{s} Rs {v:,.2f}' for s, v in sorted(sums.items()))] if sums else []
    if 'Not set' in sums:
        notes.append('Some employees have no work state, so their PT is shown under "Not set". Set it in Statutory Compliance > Employee profiles.')
    return cols, rows, totals_of(rows, ['earnings', 'pt']), notes


# ------------------------------------------------------------------ Branch salary cost: by work location (state)
@report('branch-wise', 'Branch-Wise Payroll', 'rep_branch_wise', 'Payroll cost split by branch / work location.')
def r_branch_wise(c):
    profiles, cs, state_of = _states(c['company'])
    if not any((p.state or '').strip() for p in profiles.values()) and not (cs and (cs.state or '').strip()):
        return _ORIGINAL['branch-wise'](c)           # no location set anywhere: keep the department split with its note
    groups = defaultdict(lambda: {'count': 0, 'earnings': ZERO, 'deductions': ZERO, 'net': ZERO})
    for l in run_lines(c['company'], c['run']):
        g = groups[state_of(l.employee, profiles, cs) or 'Location not set']
        g['count'] += 1
        g['earnings'] += _d(l.total_earnings)
        g['deductions'] += _d(l.total_deductions)
        g['net'] += _d(l.net_pay)
    cols = [('group', 'Branch / work location', T), ('count', 'Employees', I), ('earnings', 'Total earnings', M), ('deductions', 'Total deductions', M),
            ('net', 'Net pay', M), ('avg', 'Average net pay', M), ('share', 'Share of earnings %', 'pct')]
    total = sum((g['earnings'] for g in groups.values()), ZERO)
    rows = [{'group': k, 'count': g['count'], 'earnings': g['earnings'], 'deductions': g['deductions'], 'net': g['net'],
             'avg': (g['net'] / g['count']).quantize(CENT, rounding=ROUND_HALF_UP) if g['count'] else ZERO, 'share': _pct(g['earnings'], total)}
            for k, g in sorted(groups.items())]
    totals = totals_of(rows, ['earnings', 'deductions', 'net'])
    totals['count'] = sum(r['count'] for r in rows)
    return cols, rows, totals, ['Location is the employee\'s work state (Statutory Compliance > Employee profiles); employees without one use the company state.']


# ------------------------------------------------------------------ Full and Final report: the settlement module + older records
@report('ff', 'F&F Settlement Report', 'rep_ff', 'Full and final settlements: earnings, recoveries, the net amount, what was paid and what is still pending.', needs=())
def r_ff(c):
    from .models_settlement import FinalSettlement
    cols = [('code', 'Code', T), ('name', 'Employee', T), ('last_day', 'Last working day', T), ('status', 'Status', T), ('earnings', 'Earnings', M),
            ('deductions', 'Deductions', M), ('net', 'Net amount', M), ('paid', 'Paid', M), ('pending', 'Pending', M)]
    rows = []
    for s in FinalSettlement.objects.filter(company=c['company']).select_related('employee').prefetch_related('payments').order_by('-created_at'):
        paid = _d(s.paid_total)
        rows.append({'code': s.employee.employee_code, 'name': s.employee.full_name, 'last_day': s.last_working_day.isoformat(), 'status': s.get_status_display(),
                     'earnings': _d(s.total_earnings), 'deductions': _d(s.total_deductions), 'net': _d(s.net_amount), 'paid': paid,
                     'pending': max(ZERO, abs(_d(s.net_amount)) - paid) if s.status != 'DRAFT' else abs(_d(s.net_amount))})
    notes = []
    old_rows = _ORIGINAL['ff'](c)[1]                     # settlements saved by the older F&F page are still shown
    for o in old_rows:
        rows.append({'code': o['code'], 'name': o['name'], 'last_day': o['last_day'], 'status': 'Older record', 'earnings': o['pending'] + o['leave'],
                     'deductions': o['deductions'], 'net': o['net'], 'paid': ZERO, 'pending': ZERO})
    if old_rows:
        notes.append('"Older record" rows come from the earlier F&F page; their payment is not tracked.')
    return cols, rows, totals_of(rows, ['earnings', 'deductions', 'net', 'paid', 'pending']), notes


# ------------------------------------------------------------------ dashboard KPIs
def payroll_kpis(company, employees, runs):
    """The eight payroll KPIs for the most recent payroll run of the company."""
    from .models import BankPayment
    run = runs.filter(lines__isnull=False).distinct().order_by('-created_at', '-id').first()
    out = {'run': run, 'employees': employees.filter(employment_status='ACTIVE').count(), 'gross': ZERO, 'net': ZERO, 'deductions': ZERO,
           'employer': ZERO, 'pending_approval': runs.filter(status__in=('DRAFT', 'VALIDATED')).count(), 'paid': ZERO, 'unpaid': ZERO, 'errors': 0}
    if run is None:
        return out
    lines = list(PayrollRunLine.objects.filter(payroll_run=run, employee__in=employees).select_related('employee'))
    rates = employer_rates(company)
    out['gross'] = sum((_d(l.total_earnings) for l in lines), ZERO)
    out['net'] = sum((_d(l.net_pay) for l in lines), ZERO)
    out['deductions'] = sum((_d(l.total_deductions) for l in lines), ZERO)
    out['employer'] = sum((employer_pf(l, rates) + employer_esi(l, rates) for l in lines), ZERO)
    paid = BankPayment.objects.filter(payroll_line__payroll_run=run, payroll_line__employee__in=employees, status='PAID')
    out['paid'] = sum((_d(p.amount) for p in paid), ZERO)
    out['unpaid'] = max(ZERO, out['net'] - out['paid'])
    # people whose payroll has a problem, worked out from the run in memory so the dashboard stays fast however many employees there are
    from .statutory_phase2 import profiles_of
    profiles = profiles_of(company)
    bad = set()
    in_run = set()
    for l in lines:
        in_run.add(l.employee_id)
        p = profiles.get(l.employee_id)
        emp = l.employee
        if _d(l.net_pay) < 0 or (_d(l.pf) and not (p and p.uan)) or (_d(l.esi) and not (p and p.esi_ip)) or (_d(l.tds) and not emp.pan_number):
            bad.add(l.employee_id)
    bad |= set(employees.filter(employment_status='ACTIVE').values_list('id', flat=True)) - in_run
    bad |= set(BankPayment.objects.filter(payroll_line__payroll_run=run, payroll_line__employee__in=employees, status='FAILED')
               .values_list('payroll_line__employee_id', flat=True))
    out['errors'] = len(bad)
    return out
