"""Assign employees to branches in bulk (company owner only). Branch lives in the Organisation allocation; this only sets the branch and
leaves department, designation, cost centre and project of each employee as they are."""
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import path

from .audit import log_action
from .models import Employee
from .org_models import Branch, EmployeeAllocation
from .permissions import company_owner_required

DEFAULT_BRANCHES = ('Head Office', 'Bangalore', 'Hubli')
LIMIT = 500


@company_owner_required
def branch_assign(request):
    company = request.user.company
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_defaults':
            if Branch.objects.filter(company=company).exists():
                messages.error(request, 'This company already has branches. Add or edit them under Organisation > Branches.')
            else:
                for i, name in enumerate(DEFAULT_BRANCHES):
                    Branch.objects.create(company=company, name=name, is_head_office=(i == 0))
                log_action(request, 'CREATE', company, details='Branches created: ' + ', '.join(DEFAULT_BRANCHES), company=company)
                messages.success(request, 'Branches created: ' + ', '.join(DEFAULT_BRANCHES) + '.')
        elif action == 'assign':
            ids = [int(x) for x in request.POST.getlist('emp') if x.isdigit()]
            raw = request.POST.get('branch', '')
            if not ids:
                messages.error(request, 'Tick at least one employee.')
            elif raw != 'clear' and not Branch.objects.filter(pk=raw if raw.isdigit() else 0, company=company).exists():
                messages.error(request, 'Choose a branch.')
            else:
                branch = None if raw == 'clear' else Branch.objects.get(pk=int(raw), company=company)
                n = 0
                for emp in Employee.objects.filter(company=company, pk__in=ids):
                    alloc, _ = EmployeeAllocation.objects.get_or_create(employee=emp)
                    alloc.branch = branch
                    alloc.save()
                    n += 1
                log_action(request, 'UPDATE', company, details=f'Branch {branch.name if branch else "cleared"} set for {n} employee(s)', company=company)
                messages.success(request, f'{n} employee(s) set to {branch.name if branch else "no branch"}.')
        return redirect(request.get_full_path())
    q = (request.GET.get('q') or '').strip()
    cur = (request.GET.get('cur') or '').strip()
    emps = Employee.objects.filter(company=company).select_related('org_allocation__branch').order_by('employee_code')
    if q:
        emps = emps.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(employee_code__icontains=q) | Q(department__icontains=q))
    if cur == 'none':
        emps = emps.filter(Q(org_allocation__isnull=True) | Q(org_allocation__branch__isnull=True))
    elif cur.isdigit():
        emps = emps.filter(org_allocation__branch_id=int(cur))
    total = emps.count()
    rows = []
    for e in emps[:LIMIT]:
        a = getattr(e, 'org_allocation', None)
        rows.append({'e': e, 'branch': a.branch.name if a is not None and a.branch_id else ''})
    branches = list(Branch.objects.filter(company=company, is_active=True).order_by('-is_head_office', 'name'))
    counts = [(b, EmployeeAllocation.objects.filter(branch=b, employee__company=company).count()) for b in branches]
    unset = Employee.objects.filter(company=company).filter(Q(org_allocation__isnull=True) | Q(org_allocation__branch__isnull=True)).count()
    return render(request, 'attendance_control/branch_assign.html',
                  {'rows': rows, 'total': total, 'limit': LIMIT, 'q': q, 'cur': cur, 'branches': branches, 'counts': counts, 'unset': unset,
                   'has_branches': bool(branches)})


urlpatterns = [path('attendance/branches/assign/', branch_assign, name='branch_assign')]
