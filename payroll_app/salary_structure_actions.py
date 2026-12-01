"""Edit and Delete for the Salary Structure page (company-scoped, audited).

A structure can be changed or removed here only while it is the employee's single base salary. Once an employee has dated
revisions (Salary history page), payroll reads those, so the change must be made there with an effective date."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import path
from django.views.decorators.http import require_POST

from .audit import log_action
from .models import Employee, SalaryStructure
from .permissions import company_owner_required, scope_employees
from .salary_history import BASE_DATE
from .salary_history_models import SalaryRevision

FIELDS = (('basic', 'Basic'), ('hra', 'HRA'), ('conveyance', 'Conveyance'), ('special_allowance', 'Special allowance'))


def _structure(request, pk):
    employees = scope_employees(request, Employee.objects.all())
    return get_object_or_404(SalaryStructure.objects.select_related('employee'), pk=pk, employee__in=employees)


def _is_simple(ss):
    revs = list(SalaryRevision.objects.filter(employee_id=ss.employee_id).values_list('effective_from', flat=True))
    return len(revs) == 0 or (len(revs) == 1 and revs[0] == BASE_DATE)


_DATED = ("{name} has dated salary revisions, so payroll reads those. Change the salary on the Salary history page "
          "with an effective date instead.")


@company_owner_required
@require_POST
def salary_structure_edit(request, pk):
    ss = _structure(request, pk)
    if not _is_simple(ss):
        messages.error(request, _DATED.format(name=ss.employee.full_name))
        return redirect('salary_structure')
    values, errors = {}, []
    for field, label in FIELDS:
        raw = (request.POST.get(field) or '0').replace(',', '').strip() or '0'
        try:
            v = Decimal(raw)
        except InvalidOperation:
            errors.append(f'{label} must be a number.')
            continue
        if v < 0 or (field == 'basic' and v <= 0):
            errors.append(f'{label} must be {"more than zero" if field == "basic" else "zero or more"}.')
        values[field] = v
    if errors:
        messages.error(request, ' '.join(errors))
        return redirect('salary_structure')
    with transaction.atomic():
        for f, v in values.items():
            setattr(ss, f, v)
        ss.save()                      # the salary-history signal keeps the base revision in step
    log_action(request, 'UPDATE', ss, details=f'Salary structure edited for {ss.employee.employee_code}')
    messages.success(request, f'Salary structure updated for {ss.employee.full_name}.')
    return redirect('salary_structure')


@company_owner_required
@require_POST
def salary_structure_delete(request, pk):
    ss = _structure(request, pk)
    if not _is_simple(ss):
        messages.error(request, _DATED.format(name=ss.employee.full_name))
        return redirect('salary_structure')
    emp = ss.employee
    with transaction.atomic():
        SalaryRevision.objects.filter(employee_id=emp.pk).delete()
        ss.delete()
    log_action(request, 'DELETE', emp, details=f'Salary structure deleted for {emp.employee_code}')
    messages.success(request, f'Salary structure deleted for {emp.full_name}. Released payslips are not affected.')
    return redirect('salary_structure')


urlpatterns = [
    path('salary_structure/<int:pk>/edit/', salary_structure_edit, name='salary_structure_edit'),
    path('salary_structure/<int:pk>/delete/', salary_structure_delete, name='salary_structure_delete'),
]
