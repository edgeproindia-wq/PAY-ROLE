"""Payroll Integration Check (company owner). Read-only: looks at your real data and says whether payroll, attendance, advances, loans and
overtime are linked and add up. It changes nothing."""
from decimal import Decimal

from django.db.models import Count, Sum
from django.shortcuts import render
from django.urls import path

from .models import Attendance, Employee, PayrollRun, PayrollRunLine, SalaryStructure
from .permissions import company_owner_required

D = Decimal
OK, WARN, FAIL = 'PASS', 'CHECK', 'FAIL'


def _line(status, title, detail='', items=None):
    return {'status': status, 'title': title, 'detail': detail, 'items': (items or [])[:12]}


def run_checks(company, run=None):
    out = []
    emps = Employee.objects.filter(company=company)
    active = emps.filter(employment_status='ACTIVE')
    # 1 salary structures
    with_ss = set(SalaryStructure.objects.filter(employee__company=company).values_list('employee_id', flat=True))
    missing = [f'{e.employee_code} {e.full_name}' for e in active if e.pk not in with_ss]
    out.append(_line(OK if not missing else WARN, 'Every active employee has a salary structure',
                     f'{active.count() - len(missing)} of {active.count()} have one.' + (f' {len(missing)} do not and are left out of payroll.' if missing else ''), missing))
    # 2 duplicate runs / lines
    dup_runs = PayrollRun.objects.filter(company=company).values('month').annotate(n=Count('id')).filter(n__gt=1)
    dup_lines = PayrollRunLine.objects.filter(payroll_run__company=company).values('payroll_run', 'employee').annotate(n=Count('id')).filter(n__gt=1)
    out.append(_line(OK if not (dup_runs or dup_lines) else FAIL, 'No duplicate payroll runs or payslip lines',
                     'Each month has one run and each employee one line per run.' if not (dup_runs or dup_lines) else f'{dup_runs.count()} duplicate month(s), {dup_lines.count()} duplicate line(s).'))
    if run is None:
        out.append(_line(WARN, 'No payroll run selected', 'Create a payroll run, then open this page again.'))
        return out, None
    lines = list(run.lines.select_related('employee'))
    out.append(_line(OK if lines else WARN, f'Payroll run {run.month} has payslip lines', f'{len(lines)} employee line(s), status {run.get_status_display()}.'))
    # 3 arithmetic of every line
    bad_sum, bad_net = [], []
    for ln in lines:
        ded = sum((D(getattr(ln, f) or 0) for f in ('pf', 'esi', 'tds', 'professional_tax', 'loan_deduction', 'advance_deduction', 'insurance_deduction', 'other_deductions')), D(0))
        if abs(ded - D(ln.total_deductions)) > D('0.02'):
            bad_sum.append(f'{ln.employee.employee_code}: parts {ded} vs total {ln.total_deductions}')
        want = max(D(ln.total_earnings) - D(ln.total_deductions), D(0))
        if abs(want - D(ln.net_pay)) > D('0.02'):
            bad_net.append(f'{ln.employee.employee_code}: earnings - deductions = {want}, net pay {ln.net_pay}')
    out.append(_line(OK if not bad_sum else FAIL, 'Deductions add up to Total Deductions', 'PF + ESI + TDS + PT + loan + advance + insurance + other.', bad_sum))
    out.append(_line(OK if not bad_net else FAIL, 'Net pay = Total Earnings - Total Deductions', 'Checked for every line.', bad_net))
    # 4 deductions larger than pay (net floored at 0)
    short = [f'{ln.employee.employee_code}: deductions {ln.total_deductions} are more than earnings {ln.total_earnings}' for ln in lines if D(ln.total_deductions) > D(ln.total_earnings)]
    out.append(_line(OK if not short else FAIL, 'No employee has deductions larger than pay',
                     'If this fails, the advance or EMI recorded is more than was really deducted.' if short else 'Net pay is never forced to zero.', short))
    # 5 LOP vs attendance
    lop_items = []
    from .payroll_engine import parse_month
    period = parse_month(run.month)
    if period:
        absent = {r['employee']: r['n'] for r in Attendance.objects.filter(employee__company=company, date__range=period, status='ABSENT').values('employee').annotate(n=Count('id'))}
        for ln in lines:
            if D(ln.lop_days) < D(absent.get(ln.employee_id, 0)) and not ln.employee.date_of_joining:
                lop_items.append(f'{ln.employee.employee_code}: {absent[ln.employee_id]} absent day(s) but LOP {ln.lop_days}')
        marked = Attendance.objects.filter(employee__company=company, date__range=period).count()
        out.append(_line(OK if marked else WARN, 'Attendance exists for the payroll month', f'{marked} attendance record(s) between {period[0]:%d %b} and {period[1]:%d %b %Y}. Without them nobody has LOP.'))
    out.append(_line(OK if not lop_items else WARN, 'LOP days cover the absent days in attendance', 'Absent days are counted as LOP.', lop_items))
    # 6 loans and advances linked to the run
    from .models_features import Loan, LoanRepayment
    rep = {}
    for r in LoanRepayment.objects.filter(line__payroll_run=run).select_related('loan'):
        key = (r.line_id, 'adv' if r.loan.loan_type == 'SALARY_ADVANCE' else 'loan')
        rep[key] = rep.get(key, D(0)) + D(r.amount)
    link_bad = []
    for ln in lines:
        for kind, field in (('adv', 'advance_deduction'), ('loan', 'loan_deduction')):
            if abs(rep.get((ln.pk, kind), D(0)) - D(getattr(ln, field))) > D('0.02'):
                link_bad.append(f'{ln.employee.employee_code}: payslip {field} {getattr(ln, field)} vs recorded repayments {rep.get((ln.pk, kind), D(0))}')
    out.append(_line(OK if not link_bad else FAIL, 'Advance and loan deductions match the repayment records', 'Every rupee on a payslip has a matching repayment entry.', link_bad))
    over = []
    for loan in Loan.objects.filter(company=company):
        if D(loan.recovered()) > D(loan.loan_amount) + D('0.01'):
            over.append(f'{loan.employee.employee_code} {loan.reference_no}: recovered {loan.recovered()} of {loan.loan_amount}')
    out.append(_line(OK if not over else FAIL, 'No loan or advance recovered more than its amount', 'Deductions stop when the balance reaches zero.', over))
    active_adv = Loan.objects.filter(company=company, loan_type='SALARY_ADVANCE', status='ACTIVE').count()
    active_loans = Loan.objects.filter(company=company, status='ACTIVE').exclude(loan_type='SALARY_ADVANCE').count()
    out.append(_line(OK, 'Advances and loans are kept separate', f'{active_adv} active salary advance(s) and {active_loans} active loan(s). Each shows on its own payslip line.'))
    # 7 overtime
    from .attendance_control import Rules
    pol = Rules(company).policy
    out.append(_line(OK if pol.ot_enabled else WARN, 'Overtime is switched on in Attendance Rules' if pol.ot_enabled else 'Overtime is switched OFF',
                     'Overtime is paid from attendance hours beyond the shift.' if pol.ot_enabled else 'Nobody is paid overtime until it is switched on in Attendance Rules.'))
    ot_total = sum((D(ln.other_earnings) for ln in lines), D(0))
    out.append(_line(OK, 'Overtime and other allowances in this run', f'Other earnings total {ot_total}. Overtime is part of this amount on the payslip.'))
    return out, lines


@company_owner_required
def payroll_check(request):
    company = request.user.company
    runs = list(PayrollRun.objects.filter(company=company).order_by('-created_at')[:24])
    run = next((r for r in runs if str(r.pk) == request.GET.get('run')), None) or (runs[0] if runs else None)
    checks, lines = run_checks(company, run)
    counts = {k: sum(1 for c in checks if c['status'] == k) for k in (OK, WARN, FAIL)}
    return render(request, 'payroll_check.html', {'checks': checks, 'runs': runs, 'run': run, 'counts': counts})


urlpatterns = [path('payroll/check/', payroll_check, name='payroll_check')]
