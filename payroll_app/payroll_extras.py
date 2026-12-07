"""Optional payroll deductions: professional tax, loan EMIs and insurance premiums.
Every one of them is 0 unless the company has configured it, so existing payroll
results do not change until HR adds PT slabs, loans or insurance policies."""
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q


def q(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _state_pt(company, gross, period, employee):
    """Professional tax from the state-wise dated slabs (State PT, LWF and minimum wages page).
    None means no state slabs apply, so the older company slabs are used."""
    from .models_statutory2 import CompanyStatutory, EmployeeStatutory, StatePTSlab
    if not period:
        return None
    prof = EmployeeStatutory.objects.filter(employee=employee).first() if employee is not None else None
    cs = CompanyStatutory.objects.filter(company=company).first()
    state = ((prof.state if prof and prof.state else (cs.state if cs else '')) or '').strip()
    if not state:
        return None
    rows = StatePTSlab.objects.filter(company=company, state__iexact=state, effective_from__lte=period[1])
    latest = rows.order_by('-effective_from').values_list('effective_from', flat=True).first()
    if latest is None:
        return None
    slab = (rows.filter(effective_from=latest, min_gross__lte=gross).filter(Q(max_gross__isnull=True) | Q(max_gross__gte=gross))
            .order_by('-min_gross').first())
    if slab is None:
        return Decimal('0.00')
    if period[0].month == 2 and slab.feb_amount is not None:
        return q(slab.feb_amount)
    return q(slab.amount)


def professional_tax_for(company, monthly_gross, period, employee=None):
    from .models_features import ProfessionalTaxSlab
    if company is None:
        return Decimal('0.00')
    state_amount = _state_pt(company, monthly_gross, period, employee)
    if state_amount is not None:
        return state_amount
    slab = (ProfessionalTaxSlab.objects.filter(company=company, min_monthly_gross__lte=monthly_gross)
            .filter(Q(max_monthly_gross__isnull=True) | Q(max_monthly_gross__gte=monthly_gross))
            .order_by('-min_monthly_gross').first())
    if slab is None:
        return Decimal('0.00')
    if period and period[0].month == 2 and slab.february_amount is not None:
        return q(slab.february_amount)
    return q(slab.monthly_amount)


def _released_recovered(loan, run):
    """Amount of this loan already taken in RELEASED payroll runs (this run excluded)."""
    from django.db.models import Sum
    from .models_features import LoanRepayment
    total = (LoanRepayment.objects.filter(loan=loan, line__payroll_run__status='RELEASED')
             .exclude(line__payroll_run=run).aggregate(s=Sum('amount'))['s'])
    return total or Decimal('0')


def loan_deductions(employee, run, period):
    """[(loan, amount)] - the EMI, capped at what is still to be recovered. Amounts
    already taken in OTHER runs count; this run's own earlier draft does not."""
    from django.db import transaction
    from .models_features import Loan, LoanRepayment
    if not period:
        return []
    result = []
    loans_qs = Loan.objects.filter(employee=employee, status='ACTIVE', start_date__lte=period[1])
    if transaction.get_connection().in_atomic_block:
        loans_qs = loans_qs.select_for_update()         # two payroll runs at once queue up on the loan row
    month = period[1].replace(day=1)
    for loan in loans_qs:
        # One EMI per loan per pay month: another run of the same month has already taken it.
        if LoanRepayment.objects.filter(loan=loan, month=month).exclude(line__payroll_run=run).exists():
            continue
        remaining = loan.loan_amount - loan.recovered(exclude_run=run)
        if remaining <= 0:
            # Nothing more to deduct. Close the loan only when RELEASED payroll has recovered all of it: if the EMIs that
            # cover it are still in draft runs, those drafts may be rejected or reprocessed, and the loan must then deduct again.
            if _released_recovered(loan, run) >= loan.loan_amount:
                loan.status = 'CLOSED'
                loan.save(update_fields=['status'])
            continue
        amount = q(min(loan.emi_amount, max(remaining, Decimal('0'))))
        if amount > 0:
            result.append((loan, amount))
    return result


def insurance_deduction(employee, period):
    from .models_features import InsurancePolicy
    if not period:
        return Decimal('0.00')
    start, end = period
    policies = (InsurancePolicy.objects.filter(employee=employee, status='ACTIVE', effective_from__lte=end)
                .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=start)))
    return q(sum((p.employee_premium_monthly for p in policies), Decimal('0')))


def record_loan_repayments(line, loans, period=None):
    from .models_features import LoanRepayment
    LoanRepayment.objects.filter(line=line).delete()      # reprocessing a draft replaces its EMIs
    month = period[1].replace(day=1) if period else None
    for loan, amount in loans:
        LoanRepayment.objects.create(loan=loan, line=line, amount=amount, month=month)