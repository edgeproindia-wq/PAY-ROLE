"""Organisation set-up pages: one page with a tab for each master. Company owners only."""
import datetime
import json

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import path

from .audit import log_action
from .models import Company, Employee
from .org_models import (Branch, CostCentre, Department, Designation, EmployeeAllocation, FinancialYear, Project)
from .permissions import company_owner_required

# kind -> model, title, fields: (name, label, type, required); type: text | date | check | fk:<kind> | choice
SPECS = {
    'branches': (Branch, 'Branch', 'Branches / Locations', [
        ('name', 'Branch name', 'text', True), ('code', 'Code', 'text', False), ('address', 'Address', 'text', False),
        ('city', 'City', 'text', False), ('state', 'State', 'text', False), ('pincode', 'Pincode', 'text', False),
        ('is_head_office', 'Head office', 'check', False)]),
    'departments': (Department, 'Department', 'Departments', [
        ('name', 'Department name', 'text', True), ('code', 'Code', 'text', False),
        ('head_name', 'Head of department', 'text', False), ('branch', 'Branch', 'fk:branches', False)]),
    'designations': (Designation, 'Designation', 'Designations & Job Roles', [
        ('name', 'Designation', 'text', True), ('job_role', 'Job role / description', 'text', False),
        ('department', 'Department', 'fk:departments', False), ('grade', 'Grade / level', 'text', False)]),
    'cost-centres': (CostCentre, 'Cost Centre', 'Cost Centres', [
        ('code', 'Code', 'text', True), ('name', 'Name', 'text', True)]),
    'projects': (Project, 'Project', 'Projects', [
        ('code', 'Code', 'text', True), ('name', 'Project name', 'text', True), ('cost_centre', 'Cost centre', 'fk:cost-centres', False),
        ('start_date', 'Start date', 'date', False), ('end_date', 'End date', 'date', False),
        ('status', 'Status', 'choice', True)]),
    'financial-years': (FinancialYear, 'Financial Year', 'Financial Years', [
        ('label', 'Label (e.g. 2026-27)', 'text', True), ('start_date', 'Start date', 'date', True),
        ('end_date', 'End date', 'date', True), ('is_current', 'Current year', 'check', False),
        ('is_locked', 'Locked (no changes)', 'check', False)]),
}
TABS = [('company', 'Company')] + [(k, v[2]) for k, v in SPECS.items()] + [('allocation', 'Employee Allocation')]
# What blocks a delete: (related model, field)
USED_BY = {
    'branches': [(Department, 'branch'), (EmployeeAllocation, 'branch')],
    'departments': [(Designation, 'department'), (EmployeeAllocation, 'department')],
    'designations': [(EmployeeAllocation, 'designation')],
    'cost-centres': [(Project, 'cost_centre'), (EmployeeAllocation, 'cost_centre')],
    'projects': [(EmployeeAllocation, 'project')],
    'financial-years': [],
}


def _company(request):
    return request.user.company


def _clean(spec_fields, post, company):
    """Returns (values, error)."""
    vals = {}
    for name, label, typ, req in spec_fields:
        raw = (post.get(name) or '').strip()
        if typ == 'check':
            vals[name] = post.get(name) in ('on', '1', 'true')
        elif typ == 'date':
            if raw:
                try:
                    vals[name] = datetime.date.fromisoformat(raw)
                except ValueError:
                    return None, f'{label}: enter a valid date.'
            elif req:
                return None, f'{label} is required.'
            else:
                vals[name] = None
        elif typ.startswith('fk:'):
            model = SPECS[typ[3:]][0]
            if raw:
                obj = model.objects.filter(pk=raw if raw.isdigit() else 0, company=company).first()
                if obj is None:
                    return None, f'{label}: pick a value from the list.'
                vals[name] = obj
            else:
                vals[name] = None
        elif typ == 'choice':
            if raw not in dict(Project.STATUS_CHOICES):
                return None, f'{label}: pick a value from the list.'
            vals[name] = raw
        else:
            if req and not raw:
                return None, f'{label} is required.'
            maxlen = {'address': 300, 'job_role': 200}.get(name, 150)
            vals[name] = raw[:maxlen]
    if 'start_date' in vals and vals.get('start_date') and vals.get('end_date') and vals['end_date'] < vals['start_date']:
        return None, 'End date cannot be before the start date.'
    return vals, None


def _used(kind, obj):
    return sum(m.objects.filter(**{f: obj}).count() for m, f in USED_BY.get(kind, []))


def _only_one_flag(model, company, field, keep):
    model.objects.filter(company=company, **{field: True}).exclude(pk=keep.pk).update(**{field: False})


@company_owner_required
def org_page(request, tab='company'):
    company = _company(request)
    if tab not in dict(TABS):
        return redirect('org_company')
    if request.method == 'POST':
        return _post(request, company, tab)
    ctx = {'tabs': [(k, label, 'org_' + k.replace('-', '_')) for k, label in TABS], 'tab': tab, 'tab_title': dict(TABS)[tab], 'company': company}
    if tab == 'company':
        counts = {k: v[0].objects.filter(company=company).count() for k, v in SPECS.items()}
        ctx['counts'] = [(dict(TABS)[k], c) for k, c in counts.items()]
        ctx['employee_count'] = Employee.objects.filter(company=company).count()
    elif tab == 'allocation':
        ctx.update(_allocation_ctx(company, request.GET.get('q', '').strip()))
    else:
        ctx.update(_list_ctx(company, tab))
    return render(request, 'organisation/org_setup.html', ctx)


def _list_ctx(company, kind):
    model, title, _plural, fields = SPECS[kind]
    rows = []
    qs = model.objects.filter(company=company)
    for o in qs:
        cells = []
        for name, label, typ, _r in fields:
            v = getattr(o, name)
            if typ == 'check':
                v = 'Yes' if v else ''
            elif typ == 'choice':
                v = getattr(o, f'get_{name}_display')()
            elif v is None:
                v = ''
            cells.append(str(v))
        data = {}
        for name, label, typ, _r in fields:
            v = getattr(o, name + '_id', None) if typ.startswith('fk:') else getattr(o, name)
            data[name] = (v.isoformat() if isinstance(v, datetime.date) else ('' if v is None else v))
        data['pk'] = o.pk
        rows.append({'obj': o, 'cells': cells, 'data': data, 'json': json.dumps(data), 'active': o.is_active, 'used': _used(kind, o)})
    options = {}
    for name, label, typ, _r in fields:
        if typ.startswith('fk:'):
            m = SPECS[typ[3:]][0]
            options[name] = [(x.pk, str(x)) for x in m.objects.filter(company=company, is_active=True)]
        elif typ == 'choice':
            options[name] = list(Project.STATUS_CHOICES)
    return {'kind': kind, 'singular': title, 'fields': fields, 'headers': [f[1] for f in fields],
            'rows': rows, 'options': options, 'form_fields': [(f, options.get(f[0], [])) for f in fields]}


def _allocation_ctx(company, q):
    emps = Employee.objects.filter(company=company).select_related('org_allocation').order_by('employee_code')
    if q:
        from django.db.models import Q
        emps = emps.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(employee_code__icontains=q))
    opts = {k: [(x.pk, str(x)) for x in SPECS[k][0].objects.filter(company=company, is_active=True)]
            for k in ('branches', 'departments', 'designations', 'cost-centres', 'projects')}
    rows = []
    for e in emps[:500]:
        a = getattr(e, 'org_allocation', None)
        rows.append({'e': e, 'a': a, 'json': json.dumps({'employee': e.pk, 'name': e.full_name,
                                              'branch': a.branch_id if a else '', 'department': a.department_id if a else '',
                                              'designation': a.designation_id if a else '',
                                              'cost_centre': a.cost_centre_id if a else '', 'project': a.project_id if a else ''})})
    selects = [(f, label, opts[kind]) for f, label, kind in (
        ('branch', 'Branch', 'branches'), ('department', 'Department', 'departments'),
        ('designation', 'Designation', 'designations'), ('cost_centre', 'Cost centre', 'cost-centres'),
        ('project', 'Project', 'projects'))]
    return {'alloc_rows': rows, 'opts': opts, 'q': q, 'alloc_selects': selects}


def _post(request, company, tab):
    action = request.POST.get('action')
    back = redirect(f'org_{tab.replace("-", "_")}')
    if tab == 'company':
        name = (request.POST.get('name') or '').strip()[:200]
        if not name:
            messages.error(request, 'Company name is required.')
            return back
        if Company.objects.filter(name__iexact=name).exclude(pk=company.pk).exists():
            messages.error(request, 'Another company already uses that name.')
            return back
        company.name = name
        company.contact_email = (request.POST.get('contact_email') or company.contact_email).strip()[:254]
        company.contact_phone = (request.POST.get('contact_phone') or '').strip()[:15]
        company.address = (request.POST.get('address') or '').strip()[:500]
        company.save()
        log_action(request, 'UPDATE', company, details='Company profile updated', company=company)
        messages.success(request, 'Company profile saved.')
        return back
    if tab == 'allocation':
        emp = Employee.objects.filter(pk=request.POST.get('employee') or 0, company=company).first()
        if not emp:
            messages.error(request, 'Employee not found.')
            return back
        vals = {}
        for field, kind in (('branch', 'branches'), ('department', 'departments'), ('designation', 'designations'),
                            ('cost_centre', 'cost-centres'), ('project', 'projects')):
            raw = request.POST.get(field, '')
            vals[field] = SPECS[kind][0].objects.filter(pk=raw, company=company).first() if raw.isdigit() else None
        EmployeeAllocation.objects.update_or_create(employee=emp, defaults=vals)
        log_action(request, 'UPDATE', emp, details='Organisation allocation updated', company=company)
        messages.success(request, f'Allocation saved for {emp.full_name}.')
        return back
    model, title, _p, fields = SPECS[tab]
    if action == 'delete':
        obj = model.objects.filter(pk=request.POST.get('pk') or 0, company=company).first()
        if obj is None:
            messages.error(request, f'{title} not found.')
        elif _used(tab, obj):
            messages.error(request, f'This {title.lower()} is in use. Mark it inactive instead of deleting.')
        else:
            label = str(obj)
            obj.delete()
            log_action(request, 'DELETE', None, details=f'{title} deleted: {label}', company=company)
            messages.success(request, f'{title} deleted.')
        return back
    if action == 'toggle':
        obj = model.objects.filter(pk=request.POST.get('pk') or 0, company=company).first()
        if obj:
            obj.is_active = not obj.is_active
            obj.save(update_fields=['is_active'])
            log_action(request, 'UPDATE', obj, details=f'{title} {"activated" if obj.is_active else "set inactive"}', company=company)
            messages.success(request, f'{title} updated.')
        return back
    vals, err = _clean(fields, request.POST, company)
    if err:
        messages.error(request, err)
        return back
    if tab == 'financial-years' and vals['end_date'] <= vals['start_date']:
        messages.error(request, 'End date must be after the start date.')
        return back
    try:
        with transaction.atomic():
            if action == 'edit':
                obj = model.objects.filter(pk=request.POST.get('pk') or 0, company=company).first()
                if obj is None:
                    messages.error(request, f'{title} not found.')
                    return back
                if tab == 'financial-years' and obj.is_locked and request.POST.get('is_locked') in ('on', '1'):
                    messages.error(request, 'This financial year is locked. Untick "Locked" first to change it.')
                    return back
                for k, v in vals.items():
                    setattr(obj, k, v)
                obj.save()
                verb = 'updated'
            else:
                obj = model.objects.create(company=company, **vals)
                verb = 'added'
            if tab == 'financial-years' and obj.is_current:
                _only_one_flag(FinancialYear, company, 'is_current', obj)
            if tab == 'branches' and obj.is_head_office:
                _only_one_flag(Branch, company, 'is_head_office', obj)
    except IntegrityError:
        messages.error(request, f'That {title.lower()} name or code already exists.')
        return back
    log_action(request, 'CREATE' if verb == 'added' else 'UPDATE', obj, details=f'{title} {verb}: {obj}', company=company)
    messages.success(request, f'{title} {verb}.')
    return back


urlpatterns = [path('organisation/company/', org_page, {'tab': 'company'}, name='org_company')]
for _k in list(SPECS) + ['allocation']:
    urlpatterns.append(path(f'organisation/{_k}/', org_page, {'tab': _k}, name='org_' + _k.replace('-', '_')))
