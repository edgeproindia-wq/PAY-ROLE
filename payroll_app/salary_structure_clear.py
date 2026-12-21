"""Clear all salary structures of the company so they can be created again (Salary Structure page > Clear all).

Deletes: every salary structure, dated salary revision and CTC assignment of the owner's company. Keeps: employees, payroll runs,
payslips, arrears, attendance, loans, salary templates and components. An Excel backup can be downloaded first; it is in the
Bulk Upload layout, so it can be uploaded back. Needs the owner to tick the confirm box (or type DELETE ALL)."""
import io

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import path

from .audit import log_action
from .models import Employee, SalaryStructure
from .permissions import company_owner_required, scope_employees
from .salary_history_models import SalaryRevision
from .salary_mgmt_models import SalaryAssignment

PHRASE = 'DELETE ALL'


def _employees(request):
    return scope_employees(request, Employee.objects.all())


def _counts(request):
    emps = _employees(request)
    return {'structures': SalaryStructure.objects.filter(employee__in=emps).count(),
            'revisions': SalaryRevision.objects.filter(employee__in=emps).count(),
            'assignments': SalaryAssignment.objects.filter(employee__in=emps).count()}


@company_owner_required
def salary_structure_clear(request):
    if request.method == 'POST':
        typed = ' '.join((request.POST.get('confirm') or '').upper().replace('_', ' ').split())
        if request.POST.get('sure') != '1' and typed != PHRASE:
            messages.error(request, 'Nothing was deleted. Tick the box (or type DELETE ALL) to confirm.')
            return redirect('salary_structure_clear')
        emps = _employees(request)
        with transaction.atomic():
            a = SalaryStructure.objects.filter(employee__in=emps).delete()[0]
            b = SalaryRevision.objects.filter(employee__in=emps).delete()[0]
            c = SalaryAssignment.objects.filter(employee__in=emps).delete()[0]
        log_action(request, 'DELETE', None, details=f'All salary structures cleared ({a} structures, {b} revisions, {c} assignments)',
                   company=request.user.company)
        messages.success(request, f'Cleared: {a} salary structures, {b} salary revisions, {c} CTC assignments. You can create them again now.')
        return redirect('salary_structure')
    return render(request, 'salary_structure_clear.html', {'counts': _counts(request), 'phrase': PHRASE})


@company_owner_required
def salary_structure_clear_backup(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = 'Salary Structures'
    ws.append(['Employee ID', 'Employee Name', 'Basic Salary', 'HRA', 'Conveyance Allowance', 'Special Allowance', 'Salary Effective Date'])
    for c in ws[1]:
        c.font = Font(bold=True)
    for s in SalaryStructure.objects.filter(employee__in=_employees(request)).select_related('employee').order_by('employee__employee_code'):
        ws.append([s.employee.employee_code, s.employee.full_name, float(s.basic), float(s.hra), float(s.conveyance),
                   float(s.special_allowance), s.effective_from.isoformat() if s.effective_from else ''])
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="salary_structure_backup.xlsx"'
    log_action(request, 'OTHER', None, details='Downloaded salary structure backup', company=request.user.company)
    return resp


urlpatterns = [
    path('salary_structure/clear/', salary_structure_clear, name='salary_structure_clear'),
    path('salary_structure/clear/backup/', salary_structure_clear_backup, name='salary_structure_clear_backup'),
]
