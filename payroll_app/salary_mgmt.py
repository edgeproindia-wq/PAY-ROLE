"""Salary structure management pages (company owner): component master, templates, revision / increment with arrears,
monthly / annual structure, CTC breakup, gross, employer contribution and net salary estimate."""
import datetime
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone

from .audit import log_action
from .models import ArrearsRecord, Employee, PayrollRun, PayrollRunLine
from .models_phase4 import PayComponent
from .permissions import company_owner_required
from .salary_calc import CODE_RE, compute_breakup, employee_deduction_estimate, employer_for_gross, q, rates, safe_eval
from .salary_history import month_choices, salary_for_period, sync_current_structure
from .salary_history_models import SalaryRevision
from .salary_mgmt_models import CALC_CHOICES, SalaryAssignment, SalaryComponent, SalaryTemplate, SalaryTemplateLine

D = Decimal
TABS = [('sm_components', 'Components'), ('sm_templates', 'Templates'), ('sm_assign', 'Revision'), ('sm_increment', 'Increment'),
        ('sm_ctc', 'Monthly'), ('sm_ctc_annual', 'Annual'), ('sm_breakup', 'CTC breakup'), ('sm_gross', 'Gross'),
        ('sm_employer', 'Employer contribution'), ('sm_net', 'Net estimate')]
TITLES = dict(TABS, sm_ctc='Monthly Salary Structure', sm_ctc_annual='Annual Salary Structure', sm_breakup='CTC Breakup',
              sm_gross='Gross Salary Calculation', sm_employer='Employer Contribution Calculation', sm_net='Net Salary Estimation',
              sm_assign='Salary Revision', sm_increment='Increment Management', sm_templates='Salary Structure Templates',
              sm_components='Salary Components')

# code, name, kind, nature, calc_type, value, formula, taxable, sort, note
DEFAULTS = [
    ('BASIC', 'Basic Salary', 'EARNING', 'FIXED', 'PERCENT_CTC', 40, '', True, 10, ''),
    ('HRA', 'HRA', 'EARNING', 'FIXED', 'PERCENT_BASIC', 50, '', True, 20, ''),
    ('CONVEYANCE', 'Conveyance', 'EARNING', 'FIXED', 'FIXED', 1600, '', True, 30, ''),
    ('MEDICAL', 'Medical Allowance', 'EARNING', 'FIXED', 'FIXED', 1250, '', True, 40, ''),
    ('SPECIAL', 'Special Allowance', 'EARNING', 'FIXED', 'BALANCE', 0, '', True, 90, 'Takes whatever is left of the gross'),
    ('SHIFT', 'Shift Allowance', 'EARNING', 'VARIABLE', 'AUTO', 0, '', True, 100, 'Set on Attendance > Rules & Shift Allowance; paid by payroll'),
    ('OVERTIME', 'Overtime', 'EARNING', 'VARIABLE', 'AUTO', 0, '', True, 110, 'Worked out from attendance by payroll'),
    ('INCENTIVE', 'Incentives', 'EARNING', 'VARIABLE', 'AUTO', 0, '', True, 120, 'Add per employee on Other Pay Items'),
    ('EPF', 'Employee PF', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 10, 'Worked out by payroll from the PF settings'),
    ('PT', 'Professional Tax', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 20, 'Worked out by payroll from the PT slabs'),
    ('ESI', 'Employee ESI', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 30, 'Worked out by payroll from the ESI settings'),
    ('TDS', 'TDS', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 40, 'Worked out by payroll from the tax rules'),
    ('LOP', 'LOP', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 50, 'Worked out by payroll from attendance'),
    ('ADVANCE', 'Salary Advance', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 60, 'Recovered from Loan & Advance'),
    ('OTHERDED', 'Other deductions', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 70, 'Add per employee on Other Pay Items'),
    ('RECOVERY', 'Recovery', 'DEDUCTION', 'FIXED', 'AUTO', 0, '', False, 80, 'Add per employee on Other Pay Items'),
    ('ER_PF', 'Employer PF', 'EMPLOYER', 'FIXED', 'AUTO', 0, '', False, 10, 'On Basic up to the PF wage ceiling'),
    ('ER_ESI', 'Employer ESI', 'EMPLOYER', 'FIXED', 'AUTO', 0, '', False, 20, 'Only while the gross is within the ESI limit'),
]


def seed_defaults(company):
    if SalaryComponent.objects.filter(company=company).exists():
        return
    SalaryComponent.objects.bulk_create([
        SalaryComponent(company=company, code=c, name=n, kind=k, nature=nat, calc_type=ct, value=v, formula=f, taxable=t,
                        sort_order=s, note=note, is_system=True)
        for c, n, k, nat, ct, v, f, t, s, note in DEFAULTS])
    base = SalaryTemplate.objects.create(company=company, name='Standard (40% Basic)', description='Basic 40% of CTC, HRA 50% of Basic, balance in Special Allowance')
    by = {c.code: c for c in SalaryComponent.objects.filter(company=company)}
    for i, code in enumerate(['BASIC', 'HRA', 'CONVEYANCE', 'MEDICAL', 'SPECIAL']):
        c = by[code]
        SalaryTemplateLine.objects.create(template=base, component=c, calc_type=c.calc_type, value=c.value, formula=c.formula, sort_order=c.sort_order)


def template_lines(template):
    return [{'code': l.component.code, 'name': l.component.name, 'kind': l.component.kind, 'nature': l.component.nature,
             'calc_type': l.calc_type, 'value': l.value, 'formula': l.formula, 'taxable': l.component.taxable, 'sort': l.sort_order}
            for l in template.lines.select_related('component') if l.component.is_active]


def _dec(raw, label, errors, allow_zero=True):
    try:
        v = D((raw or '0').replace(',', '').strip() or '0')
    except InvalidOperation:
        errors.append(f'{label}: enter a number.')
        return D('0')
    if v < 0 or (not allow_zero and v == 0):
        errors.append(f'{label}: enter an amount above zero.' if not allow_zero else f'{label} cannot be negative.')
    return v


def _ctx(request, name, **kw):
    return dict(kw, tabs=TABS, tab=name, title=TITLES[name], company=request.user.company, page=name)


def _check_line(calc_type, value, formula, errors, label):
    """Validate a calculation setting. The formula is test-run with sample values."""
    if calc_type not in dict(CALC_CHOICES):
        errors.append(f'{label}: pick a calculation type.')
    elif calc_type == 'FORMULA':
        try:
            safe_eval(formula, {'CTC': D(100000), 'BASIC': D(40000), 'GROSS': D(90000)})
        except ValueError as e:
            if not str(e).startswith('Unknown name'):
                errors.append(f'{label}: {e}')
    elif calc_type.startswith('PERCENT') and value > 100:
        errors.append(f'{label}: a percentage cannot be above 100.')


# ------------------------------------------------------------------ components
@company_owner_required
def sm_components(request):
    company = request.user.company
    seed_defaults(company)
    if request.method == 'POST':
        action = request.POST.get('action')
        errors = []
        if action in ('add', 'edit'):
            code = (request.POST.get('code') or '').strip().upper()
            name = (request.POST.get('name') or '').strip()[:60]
            kind = request.POST.get('kind')
            nature = request.POST.get('nature')
            calc = request.POST.get('calc_type')
            value = _dec(request.POST.get('value'), 'Amount / percent', errors)
            formula = (request.POST.get('formula') or '').strip()[:200]
            obj = SalaryComponent.objects.filter(pk=request.POST.get('pk') or 0, company=company).first() if action == 'edit' else None
            if action == 'edit' and obj is None:
                errors.append('Component not found.')
            if obj is not None and obj.is_system:
                code, kind = obj.code, obj.kind
            if not CODE_RE.match(code):
                errors.append('Code must start with a capital letter and use only capital letters, digits and _ (max 20).')
            if not name:
                errors.append('Name is required.')
            if kind not in dict(SalaryComponent.KIND_CHOICES) or nature not in dict(SalaryComponent.NATURE_CHOICES):
                errors.append('Pick the type and whether it is fixed or variable.')
            if code in ('CTC', 'GROSS') or (code == 'BASIC' and kind != 'EARNING'):
                errors.append(f'{code} is reserved.')
            if calc == 'AUTO' and (obj is None or obj.calc_type != 'AUTO'):
                errors.append('"Calculated by payroll" is only for the standard statutory items.')
            _check_line(calc, value, formula, errors, 'Calculation')
            if not errors and SalaryComponent.objects.filter(company=company, code=code).exclude(pk=obj.pk if obj else 0).exists():
                errors.append(f'Code {code} is already used.')
            if errors:
                for e in errors:
                    messages.error(request, e)
            else:
                vals = dict(name=name, kind=kind, nature=nature, calc_type=calc, value=value, formula=formula if calc == 'FORMULA' else '',
                            taxable=request.POST.get('taxable') in ('on', '1'), note=(request.POST.get('note') or '')[:200])
                if obj is None:
                    obj = SalaryComponent.objects.create(company=company, code=code, sort_order=100, **vals)
                else:
                    for k, v in vals.items():
                        setattr(obj, k, v)
                    obj.save()
                log_action(request, 'UPDATE', obj, details=f'Salary component {obj.code} saved', company=company)
                messages.success(request, f'{obj.name} saved.')
        elif action in ('toggle', 'delete'):
            obj = SalaryComponent.objects.filter(pk=request.POST.get('pk') or 0, company=company).first()
            if obj is None:
                messages.error(request, 'Component not found.')
            elif action == 'toggle':
                obj.is_active = not obj.is_active
                obj.save(update_fields=['is_active'])
                messages.success(request, f'{obj.name} is now {"active" if obj.is_active else "inactive"}.')
            elif obj.is_system:
                messages.error(request, 'Standard components cannot be deleted. Make it inactive instead.')
            elif obj.template_lines.exists():
                messages.error(request, 'It is used in a salary template. Remove it from the template first.')
            else:
                log_action(request, 'DELETE', obj, details=f'Salary component {obj.code} deleted', company=company)
                obj.delete()
                messages.success(request, 'Component deleted.')
        return redirect('sm_components')
    rows = []
    for c in SalaryComponent.objects.filter(company=company):
        rows.append({'c': c, 'json': json.dumps({'pk': c.pk, 'code': c.code, 'name': c.name, 'kind': c.kind, 'nature': c.nature, 'calc_type': c.calc_type,
                                                  'value': str(c.value), 'formula': c.formula, 'taxable': c.taxable, 'note': c.note, 'system': c.is_system})})
    return render(request, 'salary_mgmt/sm.html', _ctx(request, 'sm_components', rows=rows, kinds=SalaryComponent.KIND_CHOICES,
                                                       natures=SalaryComponent.NATURE_CHOICES, calcs=CALC_CHOICES))


# ------------------------------------------------------------------ templates
@company_owner_required
def sm_templates(request):
    company = request.user.company
    seed_defaults(company)
    from .salary_sheet import ensure_templates
    ensure_templates(company)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add':
            name = (request.POST.get('name') or '').strip()[:80]
            if not name:
                messages.error(request, 'Give the template a name.')
            elif SalaryTemplate.objects.filter(company=company, name__iexact=name).exists():
                messages.error(request, 'A template with that name already exists.')
            else:
                t = SalaryTemplate.objects.create(company=company, name=name, description=(request.POST.get('description') or '')[:300])
                log_action(request, 'CREATE', t, details='Salary template created', company=company)
                return redirect('sm_template_edit', pk=t.pk)
        else:
            t = SalaryTemplate.objects.filter(pk=request.POST.get('pk') or 0, company=company).first()
            if t is None:
                messages.error(request, 'Template not found.')
            elif action == 'delete':
                if t.assignments.exists():
                    messages.error(request, 'It has been used to set employee salaries. Make it inactive instead.')
                else:
                    log_action(request, 'DELETE', t, details='Salary template deleted', company=company)
                    t.delete()
                    messages.success(request, 'Template deleted.')
            elif action == 'toggle':
                t.is_active = not t.is_active
                t.save(update_fields=['is_active'])
            elif action == 'copy':
                new_name = f'{t.name} (copy)'[:80]
                n = 2
                while SalaryTemplate.objects.filter(company=company, name=new_name).exists():
                    new_name = f'{t.name} (copy {n})'[:80]
                    n += 1
                c = SalaryTemplate.objects.create(company=company, name=new_name, description=t.description)
                for l in t.lines.all():
                    SalaryTemplateLine.objects.create(template=c, component=l.component, calc_type=l.calc_type, value=l.value,
                                                      formula=l.formula, sort_order=l.sort_order)
                return redirect('sm_template_edit', pk=c.pk)
        return redirect('sm_templates')
    rows = [{'t': t, 'n': t.lines.count(), 'used': t.assignments.count()} for t in SalaryTemplate.objects.filter(company=company)]
    return render(request, 'salary_mgmt/sm.html', _ctx(request, 'sm_templates', rows=rows))


@company_owner_required
def sm_template_edit(request, pk):
    company = request.user.company
    t = get_object_or_404(SalaryTemplate, pk=pk, company=company)
    if request.method == 'POST':
        action = request.POST.get('action')
        errors = []
        if action == 'details':
            name = (request.POST.get('name') or '').strip()[:80]
            if not name:
                errors.append('Give the template a name.')
            elif SalaryTemplate.objects.filter(company=company, name__iexact=name).exclude(pk=t.pk).exists():
                errors.append('A template with that name already exists.')
            if not errors:
                t.name, t.description = name, (request.POST.get('description') or '')[:300]
                t.save()
                messages.success(request, 'Saved.')
        elif action in ('add_line', 'save_line'):
            comp = SalaryComponent.objects.filter(pk=request.POST.get('component') or 0, company=company, is_active=True).first()
            line = t.lines.filter(pk=request.POST.get('line') or 0).first() if action == 'save_line' else None
            if comp is None and line is not None:
                comp = line.component
            if comp is None:
                errors.append('Pick a component.')
            elif comp.calc_type == 'AUTO':
                errors.append(f'{comp.name} is calculated by payroll, so it does not go in a template.')
            elif comp.kind == 'DEDUCTION':
                errors.append('Recurring deductions are set per employee on Other Pay Items, not in a template.')
            calc = request.POST.get('calc_type') or (comp.calc_type if comp else 'FIXED')
            value = _dec(request.POST.get('value'), 'Amount / percent', errors)
            formula = (request.POST.get('formula') or '').strip()[:200]
            _check_line(calc, value, formula, errors, comp.name if comp else 'Line')
            if calc == 'AUTO':
                errors.append('Pick how this line is calculated.')
            if not errors:
                if action == 'add_line' and t.lines.filter(component=comp).exists():
                    errors.append(f'{comp.name} is already in this template.')
                else:
                    if line is None:
                        line = SalaryTemplateLine(template=t, component=comp, sort_order=comp.sort_order)
                    line.calc_type, line.value, line.formula = calc, value, formula if calc == 'FORMULA' else ''
                    line.save()
                    messages.success(request, f'{comp.name} saved in the template.')
        elif action == 'remove_line':
            t.lines.filter(pk=request.POST.get('line') or 0).delete()
            messages.success(request, 'Line removed.')
        for e in errors:
            messages.error(request, e)
        log_action(request, 'UPDATE', t, details=f'Salary template {t.name} changed', company=company)
        return redirect('sm_template_edit', pk=t.pk)
    ctc = D('50000')
    raw = request.GET.get('ctc')
    errors = []
    if raw:
        ctc = _dec(raw, 'CTC', errors, allow_zero=False)
        if request.GET.get('per') == 'annual':
            ctc = q(ctc / 12)
    preview = compute_breakup(company, template_lines(t), ctc) if not errors else None
    lines = []
    for l in t.lines.select_related('component'):
        lines.append({'l': l, 'json': json.dumps({'line': l.pk, 'component': l.component_id, 'name': l.component.name, 'calc_type': l.calc_type,
                                                   'value': str(l.value), 'formula': l.formula})})
    used = set(t.lines.values_list('component_id', flat=True))
    available = [c for c in SalaryComponent.objects.filter(company=company, is_active=True).exclude(calc_type='AUTO').exclude(kind='DEDUCTION')
                 if c.pk not in used]
    return render(request, 'salary_mgmt/sm.html', _ctx(request, 'sm_templates', t=t, lines=lines, available=available, calcs=[c for c in CALC_CHOICES if c[0] != 'AUTO'],
                                                       preview=preview, ctc=ctc, ctc_annual_input=q(ctc * 12), per=request.GET.get('per', 'monthly'), edit=True, errors=errors,
                                                       preview_total=sum((x['amount'] for x in preview['employer']), D('0')) if preview else 0))


# ------------------------------------------------------------------ revision / increment
def _extras_on(emp, day):
    """Fixed recurring earnings (Medical Allowance ...) in force on a day."""
    total = D('0')
    for pc in PayComponent.objects.filter(employee=emp, kind='EARNING', active=True, calc_type='FIXED', effective_from__lte=day):
        if pc.effective_to is None or pc.effective_to >= day:
            total += pc.amount
    return total


def current_gross(emp, day=None):
    """Monthly pay in force on a day: the salary structure plus fixed recurring earnings."""
    day = day or timezone.localdate()
    ss = salary_for_period(emp, (day, day))
    return (ss.gross_salary + _extras_on(emp, day)) if ss is not None else D('0')


def current_ctc(emp):
    """The CTC on record for the employee today, or the gross plus employer contributions when none was recorded."""
    today = timezone.localdate()
    a = SalaryAssignment.objects.filter(employee=emp, effective_from__lte=today).order_by('-effective_from').first()
    if a is not None:
        return a.ctc_monthly
    ss = salary_for_period(emp, (today, today))
    if ss is None:
        return D('0')
    return q(ss.gross_salary + sum(employer_for_gross(ss.gross_salary, ss.basic, rates(emp.company)), D('0')))


def _paid_months(emp, eff):
    n = 0
    from .payroll_engine import parse_month
    for run in PayrollRun.objects.filter(company=emp.company, status='RELEASED'):
        p = parse_month(run.month)
        if p and p[0] >= eff and PayrollRunLine.objects.filter(payroll_run=run, employee=emp).exists():
            n += 1
    return n


def apply_assignment(request, emp, template, breakup, eff, note, with_arrears):
    """Save the new salary (a dated revision), the extra earnings and the CTC record; optionally the arrears."""
    msgs = []
    old_gross = current_gross(emp, eff - datetime.timedelta(days=1)) if eff > datetime.date(2000, 1, 1) else D('0')
    with transaction.atomic():
        s = breakup['structure']
        rev = SalaryRevision.objects.filter(employee=emp, effective_from=eff).first()
        if rev is None:
            rev = SalaryRevision(employee=emp, effective_from=eff, created_by=request.user)
        rev.basic, rev.hra, rev.conveyance, rev.special_allowance = s['basic'], s['hra'], s['conveyance'], s['special_allowance']
        rev.note = (note or f'Template: {template.name}')[:255]
        rev.save()
        sync_current_structure(emp)
        # extra earnings (Medical Allowance ...) become recurring pay items from the effective date
        names = set(e['name'] for e in breakup['extras'])
        names |= set(SalaryComponent.objects.filter(company=emp.company, kind='EARNING', nature='FIXED', is_active=True)
                     .exclude(calc_type='AUTO').exclude(code__in=('BASIC', 'HRA', 'CONVEYANCE', 'SPECIAL')).values_list('name', flat=True))
        for pc in PayComponent.objects.filter(employee=emp, kind='EARNING', active=True, name__in=list(names)):
            if pc.effective_from >= eff:
                pc.delete()
            elif pc.effective_to is None or pc.effective_to >= eff:
                pc.effective_to = eff - datetime.timedelta(days=1)
                pc.save(update_fields=['effective_to'])
        for e in breakup['extras']:
            if e['amount'] > 0:
                PayComponent.objects.create(company=emp.company, employee=emp, name=e['name'][:60], kind='EARNING', calc_type='FIXED',
                                            amount=e['amount'], taxable=e.get('taxable', True), effective_from=eff)
        employer_total = sum((x['amount'] for x in breakup['employer']), D('0')) + sum((x['amount'] for x in breakup['variable']), D('0'))
        SalaryAssignment.objects.update_or_create(
            employee=emp, effective_from=eff,
            defaults=dict(template=template, ctc_monthly=breakup['ctc'], gross_monthly=breakup['gross'], employer_monthly=employer_total,
                          note=(note or '')[:255], created_by=request.user))
        new_total = breakup['gross']          # basic + HRA + ... + the extra fixed earnings
        if with_arrears:
            months = _paid_months(emp, eff)
            diff = new_total - old_gross
            if months and diff > 0:
                ArrearsRecord.objects.create(employee=emp, effective_from=eff, old_basic=old_gross, new_basic=new_total, months=months)
                msgs.append(('success', f'Arrears of {q(diff * months)} ({months} month{"s" if months != 1 else ""} x {q(diff)}) will be paid in the next payroll run.'))
            elif months:
                msgs.append(('info', 'The new salary is not higher than the old one, so there are no arrears.'))
            else:
                msgs.append(('info', 'No payroll for this employee has been released from that month, so there are no arrears.'))
    log_action(request, 'UPDATE', emp, details=f'Salary set from {eff:%B %Y}: CTC {breakup["ctc"]}, gross {breakup["gross"]} ({template.name})')
    return msgs


@company_owner_required
def sm_assign(request, mode='revision'):
    company = request.user.company
    seed_defaults(company)
    page = 'sm_increment' if mode == 'increment' else 'sm_assign'
    employees = Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code')
    templates = SalaryTemplate.objects.filter(company=company, is_active=True)
    post = request.POST if request.method == 'POST' else request.GET
    emp = employees.filter(pk=post.get('employee') or 0).first()
    errors, breakup, template, eff, ctc, cur = [], None, None, None, None, None
    if emp is not None:
        cur = current_ctc(emp)
    if (request.method == 'POST' or request.GET.get('preview')) and emp is not None:
        template = templates.filter(pk=post.get('template') or 0).first()
        if template is None:
            errors.append('Pick a salary template.')
        try:
            eff = datetime.date.fromisoformat(post.get('effective_from') or '')
            if eff.day != 1:
                errors.append('A salary change must start on the first day of a month.')
        except ValueError:
            errors.append('Choose the month the new salary starts.')
        if mode == 'increment':
            pct = _dec(post.get('percent'), 'Increment %', errors, allow_zero=False)
            if cur == 0:
                errors.append('This employee has no salary yet. Use Salary Revision to set the first one.')
            ctc = q(cur * (1 + pct / 100)) if not errors else None
        else:
            amount = _dec(post.get('amount'), 'CTC', errors, allow_zero=False)
            ctc = q(amount / 12) if post.get('per') == 'annual' else q(amount)
        if emp.date_of_joining and eff and eff < emp.date_of_joining.replace(day=1):
            errors.append('That month is before the employee joined.')
        if not errors:
            breakup = compute_breakup(company, template_lines(template), ctc)
            errors.extend(breakup['errors'])
            if request.method == 'POST' and post.get('do') == 'apply' and not errors:
                try:
                    msgs = apply_assignment(request, emp, template, breakup, eff, post.get('note'), post.get('arrears') == 'on')
                except IntegrityError:
                    messages.error(request, 'That salary was just saved by someone else. Reload the page.')
                    return redirect(f'{request.path}?employee={emp.pk}')
                messages.success(request, f'New salary saved for {emp.employee_code} from {eff:%B %Y}: CTC {breakup["ctc"]} a month, gross {breakup["gross"]}.')
                for lvl, m in msgs:
                    getattr(messages, lvl)(request, m)
                return redirect(f'{request.path}?employee={emp.pk}')
    history = list(SalaryAssignment.objects.filter(employee=emp).select_related('template')[:20]) if emp else []
    return render(request, 'salary_mgmt/sm.html', _ctx(request, page, mode=mode, employees=employees, templates=templates, emp=emp, errors=errors,
                                                       breakup=breakup, months=month_choices(back=24, ahead=6), post=post, cur=cur, history=history,
                                                       ctc=ctc, eff=eff))


@company_owner_required
def sm_increment(request):
    return sm_assign(request, mode='increment')


# ------------------------------------------------------------------ structure / CTC views
def _row(emp, r, company):
    today = timezone.localdate()
    ss = salary_for_period(emp, (today, today))
    if ss is None:
        return None
    extras = D('0')
    for pc in PayComponent.objects.filter(employee=emp, kind='EARNING', active=True, effective_from__lte=today):
        if (pc.effective_to is None or pc.effective_to >= today) and pc.calc_type == 'FIXED':
            extras += pc.amount
    gross = q(ss.gross_salary + extras)
    er_pf, er_esi = employer_for_gross(ss.gross_salary, ss.basic, r)
    a = SalaryAssignment.objects.filter(employee=emp, effective_from__lte=today).order_by('-effective_from').first()
    other_er = a.employer_monthly - (er_pf + er_esi) if a and a.employer_monthly > er_pf + er_esi else D('0')
    ctc = q(gross + er_pf + er_esi + other_er)
    est = employee_deduction_estimate(company, ss.gross_salary, ss.basic)
    return {'e': emp, 'basic': ss.basic, 'hra': ss.hra, 'conveyance': ss.conveyance, 'special': ss.special_allowance, 'extras': extras,
            'gross': gross, 'er_pf': er_pf, 'er_esi': er_esi, 'er_other': q(other_er), 'ctc': ctc, 'pf': est['pf'], 'esi': est['esi'],
            'pt': est['pt'], 'tds': est['tds'], 'ded': est['total'], 'net': q(gross - est['total'])}


_COLS = ['basic', 'hra', 'conveyance', 'special', 'extras', 'gross', 'er_pf', 'er_esi', 'er_other', 'ctc', 'pf', 'esi', 'pt', 'tds', 'ded', 'net']
_FOCUS = {'sm_ctc': ('basic', 'hra', 'conveyance', 'special', 'extras', 'gross', 'ctc'),
          'sm_ctc_annual': ('basic', 'hra', 'conveyance', 'special', 'extras', 'gross', 'ctc'),
          'sm_gross': ('basic', 'hra', 'conveyance', 'special', 'extras', 'gross'),
          'sm_employer': ('gross', 'er_pf', 'er_esi', 'er_other', 'ctc'),
          'sm_net': ('gross', 'pf', 'esi', 'pt', 'tds', 'ded', 'net')}
_LABEL = {'basic': 'Basic', 'hra': 'HRA', 'conveyance': 'Conveyance', 'special': 'Special Allowance', 'extras': 'Other allowances', 'gross': 'Gross',
          'er_pf': 'Employer PF', 'er_esi': 'Employer ESI', 'er_other': 'Other employer', 'ctc': 'CTC', 'pf': 'Employee PF', 'esi': 'Employee ESI',
          'pt': 'Prof. Tax', 'tds': 'TDS (est.)', 'ded': 'Total deductions', 'net': 'Net (est.)'}


def _ctc_page(request, name):
    company = request.user.company
    r = rates(company)
    q_ = (request.GET.get('q') or '').strip().lower()
    annual = name == 'sm_ctc_annual'
    mult = D(12) if annual else D(1)
    cols = _FOCUS[name]
    rows, totals = [], {c: D('0') for c in cols}
    for emp in Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code'):
        if q_ and q_ not in f'{emp.employee_code} {emp.first_name} {emp.last_name}'.lower():
            continue
        row = _row(emp, r, company)
        if row is None:
            continue
        vals = [q(row[c] * mult) for c in cols]
        for c, v in zip(cols, vals):
            totals[c] += v
        rows.append({'e': emp, 'vals': vals})
    return render(request, 'salary_mgmt/sm.html', _ctx(request, name, headers=[_LABEL[c] for c in cols], rows=rows, q=request.GET.get('q', ''),
                                                       totals=[totals[c] for c in cols], annual=annual, rates=r, structure=True))


def _make_ctc_view(name):
    @company_owner_required
    def view(request):
        seed_defaults(request.user.company)
        return _ctc_page(request, name)
    view.__name__ = name
    return view


sm_ctc = _make_ctc_view('sm_ctc')
sm_ctc_annual = _make_ctc_view('sm_ctc_annual')
sm_gross = _make_ctc_view('sm_gross')
sm_employer = _make_ctc_view('sm_employer')
sm_net = _make_ctc_view('sm_net')


@company_owner_required
def sm_breakup(request):
    company = request.user.company
    seed_defaults(company)
    employees = Employee.objects.filter(company=company).order_by('employee_code')
    emp = employees.filter(pk=request.GET.get('employee') or 0).first()
    data = None
    if emp is not None:
        row = _row(emp, rates(company), company)
        if row is not None:
            today = timezone.localdate()
            pcs = [pc for pc in PayComponent.objects.filter(employee=emp, kind='EARNING', active=True, effective_from__lte=today)
                   if pc.effective_to is None or pc.effective_to >= today]
            earn = [('Basic Salary', row['basic']), ('HRA', row['hra']), ('Conveyance', row['conveyance']), ('Special Allowance', row['special'])]
            earn += [(pc.name, pc.amount) for pc in pcs if pc.calc_type == 'FIXED']
            data = {'row': row, 'earnings': [(n, a, q(a * 12)) for n, a in earn if a],
                    'employer': [(n, a, q(a * 12)) for n, a in (('Employer PF', row['er_pf']), ('Employer ESI', row['er_esi']),
                                                                 ('Other employer contributions', row['er_other'])) if a],
                    'deductions': [(n, a, q(a * 12)) for n, a in (('Employee PF', row['pf']), ('Employee ESI', row['esi']),
                                                                   ('Professional Tax', row['pt']), ('TDS (estimate)', row['tds'])) if a],
                    'annual': {k: q(row[k] * 12) for k in ('gross', 'ctc', 'net')}}
    return render(request, 'salary_mgmt/sm.html', _ctx(request, 'sm_breakup', employees=employees, emp=emp, data=data))


urlpatterns = [
    path('salary-management/components/', sm_components, name='sm_components'),
    path('salary-management/templates/', sm_templates, name='sm_templates'),
    path('salary-management/templates/<int:pk>/', sm_template_edit, name='sm_template_edit'),
    path('salary-management/revision/', sm_assign, name='sm_assign'),
    path('salary-management/increment/', sm_increment, name='sm_increment'),
    path('salary-management/monthly/', sm_ctc, name='sm_ctc'),
    path('salary-management/annual/', sm_ctc_annual, name='sm_ctc_annual'),
    path('salary-management/breakup/', sm_breakup, name='sm_breakup'),
    path('salary-management/gross/', sm_gross, name='sm_gross'),
    path('salary-management/employer/', sm_employer, name='sm_employer'),
    path('salary-management/net/', sm_net, name='sm_net'),
]
