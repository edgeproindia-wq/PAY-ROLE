"""Loan lifecycle: approval, cancellation and the repayment schedule.

Pending -> Approved -> (disbursement journal) Active -> Completed. A loan can be Cancelled before it is disbursed.
Disbursement and its journal live in accounting.post_loan_disbursement.
"""
import math
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .audit import log_action
from .models_features import Loan, LoanRepayment

CENT = Decimal('0.01')


def approve_loan(request, loan_id):
    """Error message, or '' when approved."""
    with transaction.atomic():
        loan = Loan.objects.select_for_update().get(pk=loan_id, company=request.user.company)
        if loan.status != 'PENDING':
            return f'Loan {loan.reference_no} is {loan.get_status_display()}, not pending approval.'
        loan.status, loan.approved_by, loan.approved_at = 'APPROVED', request.user, timezone.now()
        loan.save(update_fields=['status', 'approved_by', 'approved_at'])
        log_action(request, 'APPROVE', loan, details=f'Loan {loan.reference_no} approved')
    return ''


def cancel_loan(request, loan_id):
    """Error message, or '' when cancelled. Only a loan that has not been disbursed can be cancelled."""
    with transaction.atomic():
        loan = Loan.objects.select_for_update().get(pk=loan_id, company=request.user.company)
        if loan.status not in ('PENDING', 'APPROVED'):
            return f'Loan {loan.reference_no} is {loan.get_status_display()} and cannot be cancelled here. If it was disbursed, reverse its journal first.'
        loan.status = 'CANCELLED'
        loan.save(update_fields=['status'])
        log_action(request, 'UPDATE', loan, details=f'Loan {loan.reference_no} cancelled')
    return ''


def _add_months(d, n):
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def schedule_rows(loan):
    """[{month, emi, paid, status}] one row per month, from the start month until the loan amount is covered.
    PAID = taken in released payroll, DRAFT = in a payroll run not yet released, DUE = still to come, MISSED = month passed with nothing taken."""
    emi = Decimal(loan.emi_amount)
    if emi <= 0:
        return []
    count = int(math.ceil(Decimal(loan.loan_amount) / emi))
    reps = {}
    for r in LoanRepayment.objects.filter(loan=loan, month__isnull=False).select_related('line__payroll_run'):
        reps[r.month] = r
    this_month = timezone.localdate().replace(day=1)
    rows, left = [], Decimal(loan.loan_amount)
    first = loan.start_date.replace(day=1)
    for i in range(count):
        month = _add_months(first, i)
        due = min(emi, left).quantize(CENT)
        left -= due
        r = reps.get(month)
        if r and r.line.payroll_run.status == 'RELEASED':
            status, paid = 'PAID', r.amount
        elif r:
            status, paid = 'DRAFT', Decimal('0.00')
        elif loan.status in ('CLOSED', 'CANCELLED') or month >= this_month:
            status, paid = 'DUE', Decimal('0.00')
        else:
            status, paid = 'MISSED', Decimal('0.00')
        rows.append({'month': month, 'emi': due, 'paid': paid, 'status': status})
    return rows
