"""Payroll line calculation.

Before this module existed, every run stored net_pay = gross_salary: no PF,
ESI, TDS, loss-of-pay, arrears or reimbursements were ever applied, even
though the Statutory Compliance / Income Tax pages computed them. The rates
and slabs below are exactly the ones those existing pages already use, so the
payslip now matches the compliance reports.

Loss of pay: ABSENT attendance = 1 day, HALF_DAY = 0.5 day, within the run's
month. Approved leave is paid (attendance status LEAVE is not LOP).
"""
import calendar
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction

from .models import (
    ArrearsRecord, Attendance, CompanySettings, PayrollRunLine, Reimbursement, SalaryStructure,
)

TWO = Decimal('0.01')
ESI_GROSS_LIMIT = Decimal('21000')


def q(value):
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


def parse_month(label):
    """'August 2026' / 'Aug 2026' / '2026-08' -> (first_day, last_day) or None."""
    label = (label or '').strip()
    for fmt in ('%B %Y', '%b %Y', '%Y-%m', '%m-%Y', '%m/%Y'):
        try:
            d = datetime.datetime.strptime(label, fmt).date()
            last = calendar.monthrange(d.year, d.month)[1]
            return d.replace(day=1), d.replace(day=last)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Income tax (TDS) - NEW REGIME, FY 2025-26 (Finance Act 2025).
# CONFIRM WITH YOUR CA before production use, and review every budget year:
# only this block needs changing when the rules change.
# ---------------------------------------------------------------------------
TAX_RULES = {
    '2025-26': {
        'standard_deduction': Decimal('75000'),
        'slabs': [(Decimal('400000'), Decimal('0')), (Decimal('800000'), Decimal('0.05')),
                  (Decimal('1200000'), Decimal('0.10')), (Decimal('1600000'), Decimal('0.15')),
                  (Decimal('2000000'), Decimal('0.20')), (Decimal('2400000'), Decimal('0.25')),
                  (None, Decimal('0.30'))],
        'rebate_limit': Decimal('1200000'),   # section 87A: no tax up to this taxable income
        'cess': Decimal('0.04'),
    },
}
# FY 2026-27: the Union Budget of 1 February 2026 left the new-regime slabs, the Rs 75,000 standard deduction and the
# Rs 12 lakh section 87A rebate unchanged, so the numbers are the same as FY 2025-26. Confirm with your CA, as above.
TAX_RULES['2026-27'] = dict(TAX_RULES['2025-26'])
CURRENT_TAX_YEAR = '2026-27'


def tax_year_for_period(period):
    """Financial year (April-March) a payroll month belongs to: September 2026 -> '2026-27'.
    If the rules for that year are not configured yet, the latest earlier year is used and a warning is logged,
    so payroll is never blocked on 1 April. ADD THE NEW YEAR TO TAX_RULES (after your CA confirms it) every April."""
    import logging
    if not period:
        return CURRENT_TAX_YEAR
    d = period[0]
    start_year = d.year if d.month >= 4 else d.year - 1
    year = f'{start_year}-{(start_year + 1) % 100:02d}'
    known = set(TAX_RULES) | _saved_tax_years()
    if year in known:
        return year
    earlier = sorted(y for y in known if y < year)
    chosen = earlier[-1] if earlier else CURRENT_TAX_YEAR
    warned = tax_year_for_period.__dict__.setdefault('_warned', set())
    if year not in warned:                      # say it once per server start, not once per employee
        warned.add(year)
        logging.getLogger(__name__).warning('No tax rules configured for FY %s - using FY %s. Add the new year to TAX_RULES.', year, chosen)
    return chosen


def _tax_rules(tax_year):
    """Rules for a tax year: a row saved on the TDS and tax year page wins, otherwise the built-in table above."""
    from .models_statutory2 import TaxYearRule
    row = TaxYearRule.objects.filter(tax_year=tax_year).first()
    return row.as_rules() if row else TAX_RULES[tax_year]


def _saved_tax_years():
    from .models_statutory2 import TaxYearRule
    return set(TaxYearRule.objects.values_list('tax_year', flat=True))


def annual_tax(annual_gross, tax_year=CURRENT_TAX_YEAR):
    """Annual income tax incl. cess on salary income under the new regime."""
    rules = _tax_rules(tax_year)
    taxable = max(Decimal(annual_gross) - rules['standard_deduction'], Decimal('0'))
    tax, lower = Decimal('0'), Decimal('0')
    for upper, rate in rules['slabs']:
        top = taxable if upper is None else min(taxable, upper)
        if top > lower:
            tax += (top - lower) * rate
        if upper is None or taxable <= upper:
            break
        lower = upper
    if taxable <= rules['rebate_limit']:
        tax = Decimal('0')                                   # 87A rebate
    else:
        tax = min(tax, taxable - rules['rebate_limit'])      # marginal relief just above the limit
    return q(tax * (1 + rules['cess']))


def monthly_tds(annual_gross, tax_year=CURRENT_TAX_YEAR):
    """Monthly TDS = annual tax / 12. Used by payroll AND the Income Tax page."""
    return q(annual_tax(annual_gross, tax_year) / 12)


# ---------------------------------------------------------------------------
# Provident fund wage ceiling (statutory). The 12% contribution is mandatory only up to the ceiling:
# Rs 15,000 until 16 September 2026, Rs 25,000 from 17 September 2026 (Notification S.O. 5109(E) of 17 Sep 2026).
# Add a (first day, ceiling) row when the law changes. A month that straddles a change (September 2026) is split by days:
# 1-16 September at the old ceiling, 17-30 September at the new one, in one single contribution for the month.
# ---------------------------------------------------------------------------
PF_WAGE_CEILINGS = [(datetime.date(1900, 1, 1), Decimal('15000')), (datetime.date(2026, 9, 17), Decimal('25000'))]


def _pf_table():
    """The built-in ceilings above plus any row saved in Settings > Statutory Rates."""
    from .statutory_rules import table_for
    return table_for('PF_CEILING', PF_WAGE_CEILINGS)


def pf_ceiling_on(day):
    table = _pf_table()
    ceiling = table[0][1]
    for first_day, value in table:
        if day >= first_day:
            ceiling = value
    return ceiling


def pf_wage_for_month(basic, start, end):
    """PF wages for a FULL month (start..end): the basic, capped at the ceiling in force on each day of the month."""
    basic = Decimal(basic)
    days = (end - start).days + 1
    cuts = [d for d, _ in _pf_table() if start < d <= end]
    bounds = [start] + cuts + [end + datetime.timedelta(days=1)]
    total = Decimal('0')
    for i in range(len(bounds) - 1):
        total += min(basic, pf_ceiling_on(bounds[i])) * (bounds[i + 1] - bounds[i]).days
    return total / days


def _company_rates(company, day=None):
    """Employee PF and ESI rates (as fractions). A row in Settings > Statutory Rates that is in force on `day` wins;
    otherwise the percentage saved in the company Settings is used, as before."""
    from .statutory_rules import saved_value_on
    cs = CompanySettings.objects.filter(company=company).first() if company else None
    pf_pct = Decimal(cs.pf_percentage) if cs else Decimal('12')
    esi_pct = Decimal(cs.esi_percentage) if cs else Decimal('0.75')
    day = day or datetime.date.today()
    pf_pct = saved_value_on('PF_EE_PCT', day) or pf_pct
    esi_pct = saved_value_on('ESI_EE_PCT', day) or esi_pct
    return pf_pct / 100, esi_pct / 100


def exit_unpaid_days(employee, start, end):
    """Days of the month after the employee's last working day (from a Full & Final settlement), or 0.
    Only a last working day inside the month counts; the day itself is paid."""
    from .models import FullFinalSettlement
    s = (FullFinalSettlement.objects.filter(employee=employee, last_working_day__gte=start, last_working_day__lt=end)
         .order_by('-created_at', '-pk').first())
    return Decimal((end - s.last_working_day).days) if s else Decimal('0')


def calculate_line(run, employee, period):
    """Return a dict of PayrollRunLine field values, or None when the employee
    has no salary structure (they are skipped, as before)."""
    from .salary_history import salary_for_period
    from .settlement_calc import employee_settled
    if period and employee_settled(employee, period[1]):
        return None                               # left the company: salary is paid in the full and final settlement
    ss = salary_for_period(employee, period)      # the salary in force for this payroll month
    if ss is None:
        return None

    pf_rate, esi_rate = _company_rates(employee.company, period[1] if period else None)
    gross = q(ss.gross_salary)

    days_in_month, lop_days = 0, Decimal('0')
    cycle_values = None
    if period:
        from .pay_cycle_calc import cycle_basis
        cycle_values = cycle_basis(run, employee, period)     # None unless the run's pay cycle uses working days
    if period and cycle_values is not None:
        start, end = period
        doj = employee.date_of_joining
        if doj and doj > end:
            return None
        days_in_month, not_joined_days, lop_days = cycle_values
    elif period:
        start, end = period
        days_in_month = (end - start).days + 1
        att = Attendance.objects.filter(employee=employee, date__range=(start, end))
        doj = employee.date_of_joining
        if doj and doj > end:
            return None                              # BUG-06 safety net: joins after this month
        # BUG-05: days of the month before the joining date are not paid. They are kept
        # separate from LOP (absences) so nothing is counted twice.
        not_joined_days = Decimal(max((doj - start).days, 0)) if doj else Decimal('0')
        lop_days = Decimal(att.filter(status='ABSENT').count()) + Decimal(att.filter(status='HALF_DAY').count()) * Decimal('0.5')
        # Approved UNPAID leave is loss of pay too (days already marked ABSENT are not counted twice).
        from .phase5 import unpaid_leave_days
        absent_dates = set(att.filter(status__in=['ABSENT', 'HALF_DAY']).values_list('date', flat=True))
        lop_days += unpaid_leave_days(employee, max(start, doj) if doj else start, end, absent_dates)
        # Working days with no attendance at all (no punch, no entry, no approved leave) are loss of pay on their own.
        from .auto_lop import auto_lop_days
        lop_days += auto_lop_days(employee, start, end)
        lop_days = min(lop_days, Decimal(days_in_month) - not_joined_days)
        # Exit proration: days after the last working day (from the Full & Final settlement) are not paid either.
        exit_days = exit_unpaid_days(employee, start, end)
        if exit_days:
            not_joined_days = min(not_joined_days + exit_days, Decimal(days_in_month))
            lop_days = min(lop_days, Decimal(days_in_month) - not_joined_days)
    else:
        not_joined_days = Decimal('0')

    lop_amount = q(gross / days_in_month * lop_days) if days_in_month and lop_days else Decimal('0.00')
    not_joined_amount = q(gross / days_in_month * not_joined_days) if days_in_month and not_joined_days else Decimal('0.00')
    pay_factor = (Decimal(days_in_month) - lop_days - not_joined_days) / days_in_month if days_in_month else Decimal('1')
    if period:                                  # PF wages: the basic capped at the statutory ceiling (split by days in a month that changes it)
        pf_wages = pf_wage_for_month(ss.basic, period[0], period[1]) * pay_factor
    else:
        pf_wages = min(Decimal(ss.basic), pf_ceiling_on(datetime.date.today())) * pay_factor
    earned_gross = gross - lop_amount - not_joined_amount

    # Claim unpaid arrears / approved reimbursements for THIS run only, so they
    # can never be paid twice across runs.
    arrears_qs = ArrearsRecord.objects.filter(employee=employee, paid_in_run__isnull=True, settled_in__isnull=True)
    arrears_total = q(sum((a.total_arrears for a in arrears_qs), Decimal('0')))
    arrears_qs.update(paid_in_run=run)

    reimb_qs = Reimbursement.objects.filter(employee=employee, status='APPROVED', paid_in_run__isnull=True, settled_in__isnull=True)
    reimb_total = q(sum((r.amount for r in reimb_qs), Decimal('0')))
    reimb_qs.update(paid_in_run=run)

    pf = q(pf_wages * pf_rate)
    from .statutory_rules import esi_limit_on
    from .fixes_module13 import esi_continues         # cover continues to the end of the contribution period once ESI has been taken in it
    _covered = gross <= esi_limit_on(period[1] if period else datetime.date.today()) or bool(period and esi_continues(employee, run, period))
    esi = q(earned_gross * esi_rate) if _covered else Decimal('0.00')
    tax_year = tax_year_for_period(period)
    tds = monthly_tds(gross * 12, tax_year)
    # Optional deductions: all 0 unless HR configured PT slabs, loans or insurance.
    from .payroll_extras import insurance_deduction, loan_deductions, professional_tax_for
    pt = professional_tax_for(employee.company, earned_gross, period, employee=employee)
    loans = loan_deductions(employee, run, period)
    loan_total = q(sum((amount for ln, amount in loans if ln.loan_type != 'SALARY_ADVANCE'), Decimal('0')))
    advance_total = q(sum((amount for ln, amount in loans if ln.loan_type == 'SALARY_ADVANCE'), Decimal('0')))
    insurance = insurance_deduction(employee, period)
    # Other recurring allowances / deductions set by HR (0 unless configured).
    from .phase4 import component_totals
    other_earn, other_taxable, other_ded, _ = component_totals(employee, period, pay_factor)
    from .attendance_control import attendance_earnings      # overtime, shift allowance, approved leave encashment (0 unless HR set them up)
    _att_amount, _att_taxable = attendance_earnings(employee, run, period, gross, days_in_month)
    other_earn += _att_amount
    from .attendance_control import shift_allowance_for
    _shift_al = min(q(shift_allowance_for(employee, period)), q(_att_amount))
    other_taxable += _att_taxable
    from .advanced_module import variable_pay_claim      # approved incentives, commission and bonus not yet paid
    _vp, _vp_taxable = variable_pay_claim(employee, run, period)
    other_earn += _vp
    other_taxable += _vp_taxable
    if other_taxable:
        tds = monthly_tds((gross + other_taxable) * 12)

    total_earnings = q(earned_gross + arrears_total + reimb_total + other_earn)
    # Loan EMI and salary advance recovery can never take more than is payable after the statutory deductions. What cannot be
    # taken this month is simply not recorded as recovered, so the balance stays true and the rest is recovered in later months.
    _recovery_room = max(total_earnings - q(pf + esi + tds + pt + insurance + other_ded), Decimal('0'))
    _capped = []
    for _ln, _amt in loans:
        _take = q(min(_amt, _recovery_room))
        _recovery_room -= _take
        if _take > 0:
            _capped.append((_ln, _take))
    loans = _capped
    loan_total = q(sum((amount for ln, amount in loans if ln.loan_type != 'SALARY_ADVANCE'), Decimal('0')))
    advance_total = q(sum((amount for ln, amount in loans if ln.loan_type == 'SALARY_ADVANCE'), Decimal('0')))
    total_deductions = q(pf + esi + tds + pt + loan_total + advance_total + insurance + other_ded)
    net = q(total_earnings - total_deductions)           # never hidden: a negative net pay stays negative and stops validation

    return {
        'payslip_number': f"PS-{run.pk:05d}-{employee.employee_code}",
        'basic': q(ss.basic), 'hra': q(ss.hra), 'conveyance': q(ss.conveyance),
        'special_allowance': q(ss.special_allowance), 'gross_salary': gross,
        'days_in_month': days_in_month, 'lop_days': lop_days, 'lop_amount': lop_amount,
        'arrears': arrears_total, 'reimbursements': reimb_total,
        'total_earnings': total_earnings, 'pf': pf, 'esi': esi, 'tds': tds,
        'professional_tax': pt, 'loan_deduction': loan_total, 'advance_deduction': advance_total, 'insurance_deduction': insurance,
        'other_earnings': other_earn, 'shift_allowance': _shift_al, 'other_deductions': other_ded,
        'total_deductions': total_deductions, 'net_pay': net,
        '_loans': loans,
    }


@transaction.atomic
def build_run_lines(run, employees):
    """Create one line per employee (idempotent: an existing line for the same
    employee in this run is replaced, never duplicated). Returns (created, skipped)."""
    from .pay_cycle_calc import period_for_run
    period = period_for_run(run)          # the pay cycle's own dates, or the month label for runs without one
    created, skipped = 0, []
    for emp in employees:
        values = calculate_line(run, emp, period)
        if values is None:
            skipped.append(emp)
            continue
        loans = values.pop('_loans', [])
        line, _ = PayrollRunLine.objects.update_or_create(payroll_run=run, employee=emp, defaults=values)
        from .payroll_extras import record_loan_repayments
        record_loan_repayments(line, loans, period)
        created += 1
    return created, skipped


@transaction.atomic
def release_claims(run, employees):
    """Before reprocessing, give back the arrears/reimbursements this run had
    claimed so they are recalculated instead of lost."""
    ArrearsRecord.objects.filter(paid_in_run=run, employee__in=employees).update(paid_in_run=None)
    Reimbursement.objects.filter(paid_in_run=run, employee__in=employees).update(paid_in_run=None)
    from .advanced_module import release_variable_pay
    release_variable_pay(run, employees)
    from .overtime_module import release_overtime
    release_overtime(run, employees)
