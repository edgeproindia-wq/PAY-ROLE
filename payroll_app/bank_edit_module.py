"""Bank Transfer page: HR edits an employee's bank details right from the row. Account number and IFSC use the same rules as the employee form."""
import re

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import path
from django.views.decorators.http import require_POST

from .audit import log_action
from .models import BankPayment, Employee
from .permissions import company_owner_required, scope_employees

BANK_STATUS = {'UNVERIFIED', 'VERIFIED', 'INACTIVE'}


@company_owner_required
@require_POST
def bank_edit(request, pk):
    emp = get_object_or_404(scope_employees(request, Employee.objects.all()), pk=pk)
    name = (request.POST.get('bank_name') or '').strip()[:120]
    holder = (request.POST.get('account_holder_name') or '').strip()[:150]
    acc = re.sub(r'\s+', '', request.POST.get('bank_account_no') or '')
    ifsc = (request.POST.get('ifsc_code') or '').strip().upper()
    branch = (request.POST.get('bank_branch') or '').strip()[:150]
    status = request.POST.get('bank_status') or 'UNVERIFIED'
    if status not in BANK_STATUS:
        status = 'UNVERIFIED'
    if acc and not re.fullmatch(r'\d{9,18}', acc):
        messages.error(request, f'{emp.full_name}: account number must be 9 to 18 digits. Nothing saved.')
        return redirect('bank_transfer')
    if ifsc and not re.fullmatch(r'[A-Z]{4}0[A-Z0-9]{6}', ifsc):
        messages.error(request, f'{emp.full_name}: enter a valid 11-character IFSC (example HDFC0001234). Nothing saved.')
        return redirect('bank_transfer')
    with transaction.atomic():
        emp.bank_name, emp.account_holder_name, emp.bank_account_no = name, holder, acc
        emp.ifsc_code, emp.bank_branch, emp.bank_status = ifsc, branch, status
        emp.save(update_fields=['bank_name', 'account_holder_name', 'bank_account_no', 'ifsc_code',
                                'bank_branch', 'bank_status', 'updated_at'])
        refreshed = 0
        if emp.has_bank_details:
            # Payments not yet sent to the bank take the new details. Sent (INITIATED) and paid ones are never changed.
            for p in BankPayment.objects.filter(payroll_line__employee=emp, status='PENDING'):
                p.bank_name, p.account_holder_name = emp.bank_name, emp.account_holder_name or emp.full_name
                p.account_no, p.ifsc_code = emp.bank_account_no, emp.ifsc_code
                p.save(update_fields=['bank_name', 'account_holder_name', 'account_no', 'ifsc_code', 'updated_at'])
                refreshed += 1
        log_action(request, 'UPDATE', emp, company=emp.company,
                   details=f'Bank details edited from Bank Transfer for {emp.employee_code} (account ending {acc[-4:] if acc else "-"})')
    msg = f'Bank details saved for {emp.full_name}.'
    if refreshed:
        msg += f' {refreshed} pending payment(s) updated.'
    if not emp.has_bank_details:
        msg += ' Still missing account number or IFSC.'
    messages.success(request, msg)
    return redirect('bank_transfer')


urlpatterns = [path('bank_transfer/employee/<int:pk>/bank/', bank_edit, name='bank_edit')]
