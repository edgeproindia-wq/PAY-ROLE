"""Full and final settlement calculation. Every rate and limit comes from the dated Statutory Rates, the salary history,
the leave policy and the payroll lines - nothing is typed in here."""
import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Sum

from .models import ArrearsRecord, Attendance, PayrollRunLine
from .models_features import Loan, LoanRepayment
from .models_settlement import FinalSettlement, SettlementItem

D0 = Decimal('0.00')


def q(v):
    return Decimal(v).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def month_start(label):
    try:
        return datetime.datetime.strptime((label or '').strip(), '%B %Y').date()
    except ValueError:
        return None


def month_end(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def next_month(d):
    return (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def employee_settled(employee, day):
    """True when an approved settlement already pays this employee's salary for the month ending on `day` (payroll skips them)."""
    return FinalSettlement.objects.filter(employee=employee, status__in=('APPROVED', 'PAID'), salary_from__isnull=False, salary_from__lte=day).exists()


def covered_months(employee):
    out = set()
    for l in PayrollRunLine.objects.filter(employee=employee, payroll_run__status__in=('APPROVED', 'RELEASED')).select_related('payroll_run'):
        m = month_start(l.payroll_run.month)
        if m:
            out.add(m)
    return out


def salary_months(employee, lwd):
    """Months whose salary is paid in the settlement: after the last month already approved or released in payroll, up to the last working day's month."""
    last = month_end(lwd).replace(day=1)
    covered = {m for m in covered_months(employee) if m <= last}
    if last in covered:
        return []
    if not covered:
        return [last]
    months, m = [], next_month(max(covered))
    while m <= last:
        months.append(m)
        m = next_month(m)
    return months


def _fy_start(day):
    return datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def compute(s):
    """Return [(kind, code, label, amount, note, sort)] for every automatic component."""
    from .attendance_control import daily_basic
    from .leave import leave_balance
    from .attendance_models import LeavePolicy
    from .payroll_engine import _company_rates, annual_tax, pf_wage_for_month, tax_year_for_period
    from .payroll_extras import professional_tax_for
    from .phase5 import unpaid_leave_days
    from .salary_history import salary_for_period
    from .statutory_phase2 import gratuity_rows
    from .statutory_rules import esi_limit_on, value_on

    emp, lwd, co = s.employee, s.last_working_day, s.company
    out = []

    # 1. salary until the last working day (months not yet paid through payroll)
    months = salary_months(emp, lwd)
    salary_total = pf_total = esi_total = pt_total = D0
    notes = []
    first_month = months[0] if months else None
    for m in months:
        end = month_end(m)
        ss = salary_for_period(emp, (m, end))
        if ss is None:
            notes.append(f'{m:%b %Y}: no salary structure')
            continue
        dim = (end - m).days + 1
        from_day, to_day = max(m, emp.date_of_joining), min(end, lwd)
        span = max((to_day - from_day).days + 1, 0)
        att = Attendance.objects.filter(employee=emp, date__range=(from_day, to_day))
        lop = Decimal(att.filter(status='ABSENT').count()) + Decimal(att.filter(status='HALF_DAY').count()) * Decimal('0.5')
        absent_dates = set(att.filter(status__in=['ABSENT', 'HALF_DAY']).values_list('date', flat=True))
        lop += unpaid_leave_days(emp, from_day, to_day, absent_dates)
        payable = max(Decimal(span) - lop, Decimal(0))
        factor = payable / dim
        earned = q(ss.gross_salary * factor)
        salary_total += earned
        pf_rate, esi_rate = _company_rates(co, end)
        pf_total += q(pf_wage_for_month(ss.basic, m, end) * factor * pf_rate)
        if ss.gross_salary <= esi_limit_on(end):
            esi_total += q(earned * esi_rate)
        pt_total += professional_tax_for(co, earned, (m, end), employee=emp)
        notes.append(f'{m:%b %Y}: {payable:g} of {dim} days, Rs {earned}')
    s.salary_from = first_month
    out.append(('E', 'E_SALARY', 'Salary until the last working day', q(salary_total), '; '.join(notes) or 'Salary for the exit month is already in an approved payroll run.', 10))

    # 2. pending arrears
    arrears = [a for a in ArrearsRecord.objects.filter(employee=emp, paid_in_run__isnull=True, settled_in__isnull=True)]
    out.append(('E', 'E_ARREARS', 'Pending arrears', q(sum((a.total_arrears for a in arrears), Decimal(0))), f'{len(arrears)} unpaid arrears record(s)' if arrears else '', 20))

    # 3. leave encashment (leave types the company policy allows to encash)
    per_day = daily_basic(emp, lwd)
    enc_total, enc_notes = D0, []
    try:
        balance = leave_balance(emp, lwd.year)
    except Exception:
        balance = {}
    for pol in LeavePolicy.objects.filter(company=co, encashable=True):
        rem = Decimal(str(balance.get(pol.leave_type, {}).get('remaining', 0)))
        if rem > 0:
            enc_total += q(per_day * rem)
            enc_notes.append(f'{pol.leave_type}: {rem:g} days x Rs {per_day}')
    out.append(('E', 'E_LEAVE', 'Leave encashment', q(enc_total), '; '.join(enc_notes) or 'No encashable leave balance (or no leave policy with encashment).', 30))

    # 3b. approved reimbursement claims not yet paid
    from .models import Reimbursement
    claims = list(Reimbursement.objects.filter(employee=emp, status='APPROVED', paid_in_run__isnull=True, settled_in__isnull=True))
    claim_total = q(sum((c.amount for c in claims), D0))
    out.append(('E', 'E_REIMB', 'Unpaid reimbursements', claim_total, f'{len(claims)} approved claim(s) not yet paid.' if claims else 'No approved unpaid claims.', 35))

    # 4. notice period
    current = salary_for_period(emp, (lwd.replace(day=1), lwd))
    gross_now = Decimal(current.gross_salary) if current else Decimal(0)
    served = ((lwd - s.resignation_date).days + 1) if s.resignation_date else s.notice_days_required
    short = max(s.notice_days_required - served, 0)
    notice_amt = q(gross_now / 30 * short)
    text = f'Required {s.notice_days_required} days, served {served}, short {short} day(s) at Rs {q(gross_now / 30)} a day'
    if short and s.notice_mode == 'PAY':
        out.append(('E', 'E_NOTICE', 'Notice pay (paid by the company)', notice_amt, text, 40))
    elif short and s.notice_mode == 'RECOVER':
        out.append(('D', 'D_NOTICE', 'Notice period recovery', notice_amt, text, 10))

    # 5. bonus (statutory, pro rata for the year) - incentives are added as manual lines
    fy = _fy_start(lwd)
    from_day = max(fy, emp.date_of_joining)
    months_worked = max((lwd.year - from_day.year) * 12 + lwd.month - from_day.month + 1, 0)
    elig, ceiling = value_on('BONUS_ELIG', lwd), value_on('BONUS_CALC', lwd)
    pct = value_on('BONUS_MINP', lwd)
    basic = Decimal(current.basic) if current else Decimal(0)
    bonus = q(min(basic, ceiling) * months_worked * pct / 100) if basic and basic <= elig and months_worked else D0
    out.append(('E', 'E_BONUS', 'Bonus payable', bonus, f'{months_worked} month(s) from {from_day:%b %Y} at {pct}% of wages up to Rs {ceiling:,.0f}. Reduce it if bonus was already paid this year.' if bonus else 'Not eligible or nothing due.', 50))

    # 6. gratuity
    rows, need = gratuity_rows(co, lwd)
    mine = [r for r in rows if r['code'] == emp.employee_code]
    grat = mine[0] if mine else None
    out.append(('E', 'E_GRATUITY', 'Gratuity', q(grat['payable']) if grat and grat['eligible'] else D0,
                (f'{grat["counted"]} year(s) counted on basic Rs {grat["basic"]}' if grat and grat['eligible'] else f'Not eligible (needs {need:g} years of service).'), 60))

    # 7. outstanding loans and advances
    for loan in Loan.objects.filter(employee=emp, status='ACTIVE'):
        recovered = LoanRepayment.objects.filter(loan=loan, line__payroll_run__status__in=('APPROVED', 'RELEASED')).aggregate(t=Sum('amount'))['t'] or D0
        left = q(max(loan.loan_amount - recovered, D0))
        if left > 0:
            label = 'Outstanding salary advance' if loan.loan_type == 'SALARY_ADVANCE' else 'Outstanding loan'
            out.append(('D', f'D_LOAN_{loan.pk}', f'{label} ({loan.reference_no})', left, f'Rs {loan.loan_amount} less Rs {q(recovered)} recovered', 20))

    # 8. statutory deductions on the final salary
    out.append(('D', 'D_PF', 'Provident fund on final salary', q(pf_total), '', 30))
    out.append(('D', 'D_ESI', 'ESI on final salary', q(esi_total), '', 31))
    out.append(('D', 'D_PT', 'Professional tax on final salary', q(pt_total), '', 32))

    # 9. income tax on the final settlement: tax on the year's income actually earned less TDS already deducted
    fy_lines = [l for l in PayrollRunLine.objects.filter(employee=emp, payroll_run__status__in=('APPROVED', 'RELEASED')).select_related('payroll_run')
                if (month_start(l.payroll_run.month) or datetime.date(1900, 1, 1)) >= fy]
    earned_so_far = sum((l.total_earnings for l in fy_lines), D0)
    tds_so_far = sum((l.tds for l in fy_lines), D0)
    taxable_now = q(salary_total) + q(enc_total) + bonus + (notice_amt if short and s.notice_mode == 'PAY' else D0) + q(sum((a.total_arrears for a in arrears), Decimal(0)))
    year = tax_year_for_period((fy, datetime.date(fy.year + 1, 3, 31)))
    tax_due = q(max(annual_tax(earned_so_far + taxable_now, year) - tds_so_far, D0)) if taxable_now else D0
    out.append(('D', 'D_TDS', 'Income tax (TDS) on the settlement', tax_due,
                f'Tax on Rs {q(earned_so_far + taxable_now)} income for the year ({year}), less Rs {tds_so_far} already deducted. Gratuity is treated as exempt. Confirm with your CA.', 40))
    return out


def recalculate(s):
    """Refresh the automatic lines. Lines HR added or changed by hand are kept."""
    keep = {i.code: i for i in s.items.all() if i.manual or i.overridden}
    s.items.filter(manual=False, overridden=False).delete()
    for kind, code, label, amount, note, sort in compute(s):
        if code in keep:
            continue
        SettlementItem.objects.create(settlement=s, kind=kind, code=code, label=label, amount=amount, note=note, sort=sort)
    update_totals(s)


def update_totals(s):
    e = sum((i.amount for i in s.items.filter(kind='E')), D0)
    d = sum((i.amount for i in s.items.filter(kind='D')), D0)
    s.total_earnings, s.total_deductions, s.net_amount = q(e), q(d), q(e - d)
    s.save()
