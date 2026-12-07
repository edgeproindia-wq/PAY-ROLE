"""Advanced payroll: variable pay and incentives, CTC calculator, branch payroll, anomaly detection, API keys and API."""
import csv
import datetime
import hashlib
import json
import secrets
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .audit import log_action
from .models import Attendance, Employee, PayrollRun, PayrollRunLine
from .models_advanced import ApiKey, CtcOffer, VariablePay
from .permissions import company_owner_required

CENT = Decimal('0.01')
ZERO = Decimal('0.00')
MAX_AMOUNT = Decimal('99999999.99')


def q(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def _dec(text, allow_zero=True):
    try:
        v = Decimal(str(text).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        return None
    if v < 0 or v > MAX_AMOUNT or (v == 0 and not allow_zero):
        return None
    return q(v)


def _day(text):
    try:
        return datetime.date.fromisoformat((text or '').strip()[:10])
    except ValueError:
        return None


def _nav():
    return [('Variable pay and incentives', reverse('adv_variable_pay')), ('CTC calculator', reverse('adv_ctc')), ('Branch payroll', reverse('adv_branch_payroll')),
            ('Payroll anomalies', reverse('rep_anomalies')), ('API keys', reverse('adv_api_keys'))]


def _page(request, title, subtitle, **ctx):
    base = {'title': title, 'subtitle': subtitle, 'nav': _nav(), 'forms': [], 'tables': [], 'downloads': [], 'alerts': []}
    base.update(ctx)
    return render(request, 'statutory2/page.html', base)


# ------------------------------------------------------------------ variable pay: the payroll engine calls this once per employee per run
def variable_pay_claim(employee, run, period):
    """(amount, taxable amount) of approved, not yet paid variable pay up to this month. It is marked as paid in this run, so it is never paid twice."""
    if not period:
        return ZERO, ZERO
    qs = VariablePay.objects.filter(employee=employee, status='APPROVED', paid_in_run__isnull=True, pay_month__lte=period[1])
    rows = list(qs)
    total = q(sum((r.amount for r in rows), ZERO))
    taxable = q(sum((r.amount for r in rows if r.taxable), ZERO))
    if rows:
        VariablePay.objects.filter(pk__in=[r.pk for r in rows]).update(paid_in_run=run)
    return total, taxable


def release_variable_pay(run, employees):
    VariablePay.objects.filter(paid_in_run=run, employee__in=employees).update(paid_in_run=None)


@company_owner_required
def variable_pay(request):
    company = request.user.company
    emps = Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code')
    if request.method == 'POST':
        act = request.POST.get('act')
        if act == 'add':
            emp = emps.filter(pk=request.POST.get('employee') or 0).first()
            month = _day((request.POST.get('month') or '') + '-01')
            amount = _dec(request.POST.get('amount'), allow_zero=False)
            target, achieved = _dec(request.POST.get('target') or '0'), _dec(request.POST.get('achieved') or '0')
            kind = request.POST.get('kind')
            if not emp or not month or amount is None or target is None or achieved is None or kind not in dict(VariablePay.KIND_CHOICES):
                messages.error(request, 'Choose the employee, type and month, and enter an amount more than zero.')
            else:
                vp = VariablePay.objects.create(company=company, employee=emp, kind=kind, pay_month=month, target=target, achieved=achieved, amount=amount,
                                                taxable=request.POST.get('taxable') != 'no', note=(request.POST.get('note') or '')[:255], created_by=request.user)
                log_action(request, 'CREATE', vp, details=f'{vp.get_kind_display()} Rs {amount} for {emp.employee_code} ({month:%B %Y}) entered')
                messages.success(request, 'Saved. It is paid once you approve it, in the payroll of that month.')
        elif act in ('approve', 'reject', 'delete'):
            vp = VariablePay.objects.filter(pk=request.POST.get('id') or 0, company=company).first()
            if vp is None:
                messages.error(request, 'That entry was not found.')
            elif vp.paid_in_run_id:
                messages.error(request, 'It is already paid in a payroll run, so it cannot be changed.')
            elif act == 'delete':
                if vp.status == 'APPROVED':
                    messages.error(request, 'An approved entry cannot be deleted. Reject it first.')
                else:
                    vp.delete()
                    messages.success(request, 'Deleted.')
            else:
                vp.status = 'APPROVED' if act == 'approve' else 'REJECTED'
                vp.decided_by = request.user
                vp.save(update_fields=['status', 'decided_by'])
                log_action(request, 'UPDATE', vp, details=f'Variable pay {vp.status.lower()} for {vp.employee.employee_code}')
                messages.success(request, 'Approved.' if act == 'approve' else 'Rejected.')
        return redirect('adv_variable_pay')
    today = timezone.localdate()
    form = {'title': 'New incentive, commission or bonus', 'button': 'Save', 'fields': [
        {'label': 'Employee', 'name': 'employee', 'options': [(e.pk, f'{e.employee_code} - {e.full_name}') for e in emps]},
        {'label': 'Type', 'name': 'kind', 'options': list(VariablePay.KIND_CHOICES)},
        {'label': 'Paid with month', 'name': 'month', 'type': 'month', 'value': today.strftime('%Y-%m')},
        {'label': 'Target', 'name': 'target', 'type': 'number'}, {'label': 'Achieved', 'name': 'achieved', 'type': 'number'},
        {'label': 'Amount', 'name': 'amount', 'type': 'number'}, {'label': 'Taxable', 'name': 'taxable', 'options': [('yes', 'Yes'), ('no', 'No')]},
        {'label': 'Note', 'name': 'note'}]}
    rows = []
    for v in VariablePay.objects.filter(company=company).select_related('employee')[:200]:
        action = ''
        if not v.paid_in_run_id:
            action = {'post': {'act': 'approve', 'id': v.pk}, 'label': 'Approve'} if v.status != 'APPROVED' else ''
        rows.append([v.employee.employee_code, v.employee.full_name, v.get_kind_display(), v.pay_month.strftime('%b %Y'), v.target, v.achieved,
                     f'{v.achievement_pct}%' if v.achievement_pct is not None else '', f'{v.amount:,.2f}', v.get_status_display() + (' - paid' if v.paid_in_run_id else ''),
                     action, ({'post': {'act': 'reject', 'id': v.pk}, 'label': 'Reject'} if v.status == 'PENDING' else ''),
                     ({'post': {'act': 'delete', 'id': v.pk}, 'label': 'Delete'} if v.status != 'APPROVED' and not v.paid_in_run_id else '')])
    table = {'title': 'Variable pay entries', 'note': 'Approved entries are added to the payroll of the chosen month (or the next one if that month is already paid).',
             'headers': ['Code', 'Employee', 'Type', 'Month', 'Target', 'Achieved', 'Achieved %', 'Amount', 'Status', '', '', ''], 'rows': rows}
    return _page(request, 'Variable pay and incentives', 'Performance incentives, commission and bonus: enter, approve, and they flow into payroll.', forms=[form], tables=[table])


# ------------------------------------------------------------------ CTC calculator
def ctc_breakup(annual, basic_pct, hra_pct, conveyance, company, day):
    """Monthly breakup that adds up to the annual CTC: gross + employer PF + employer ESI (+ EDLI and admin charges) = CTC / 12."""
    from .statutory_rules import employee_contributions
    monthly = q(Decimal(annual) / 12)
    start = day.replace(day=1)
    gross = monthly
    contrib = None
    for _ in range(30):                              # employer cost depends on gross, gross depends on employer cost: settle it by repeating
        basic = q(gross * basic_pct / 100)
        contrib = employee_contributions(basic, gross, start, day, company)
        employer = contrib['pf_employer'] + contrib['edli'] + contrib['admin'] + contrib['esi_employer']
        new_gross = q(monthly - employer)
        if abs(new_gross - gross) < Decimal('0.01'):
            gross = new_gross
            break
        gross = new_gross
    basic = q(gross * basic_pct / 100)
    contrib = employee_contributions(basic, gross, start, day, company)
    hra = q(basic * hra_pct / 100)
    conv = min(Decimal(conveyance), max(ZERO, gross - basic - hra))
    special = q(gross - basic - hra - conv)
    employer = contrib['pf_employer'] + contrib['edli'] + contrib['admin'] + contrib['esi_employer']
    return {'monthly_ctc': monthly, 'gross': gross, 'basic': basic, 'hra': hra, 'conveyance': q(conv), 'special': special,
            'employer_pf': contrib['pf_employer'], 'edli_admin': contrib['edli'] + contrib['admin'], 'employer_esi': contrib['esi_employer'],
            'employer_total': employer, 'employee_pf': contrib['pf_employee'], 'employee_esi': contrib['esi_employee'],
            'take_home': q(gross - contrib['pf_employee'] - contrib['esi_employee'])}


@company_owner_required
def ctc_calculator(request):
    company = request.user.company
    P = request.POST if request.method == 'POST' else request.GET
    result = None
    values = {'annual': P.get('annual', ''), 'basic_pct': P.get('basic_pct', '40'), 'hra_pct': P.get('hra_pct', '40'), 'conveyance': P.get('conveyance', '1600'),
              'candidate': P.get('candidate', '')}
    if request.method == 'POST' and request.POST.get('act') == 'delete':
        CtcOffer.objects.filter(pk=request.POST.get('id') or 0, company=company).delete()
        return redirect('adv_ctc')
    if P.get('annual'):
        annual, bp, hp, cv = _dec(P.get('annual'), allow_zero=False), _dec(P.get('basic_pct'), False), _dec(P.get('hra_pct')), _dec(P.get('conveyance'))
        if None in (annual, bp, hp, cv) or bp > 100 or hp > 100:
            messages.error(request, 'Enter the annual CTC, a basic % (1-100), HRA % (0-100) and conveyance amount.')
        else:
            result = ctc_breakup(annual, bp, hp, cv, company, timezone.localdate())
            if request.method == 'POST' and request.POST.get('act') == 'save':
                name = (request.POST.get('candidate') or '').strip()[:150]
                if not name:
                    messages.error(request, 'Type the candidate name to save the offer.')
                else:
                    CtcOffer.objects.create(company=company, candidate=name, annual_ctc=annual, basic=result['basic'], hra=result['hra'], conveyance=result['conveyance'],
                                            special_allowance=result['special'], employer_pf=result['employer_pf'], employer_esi=result['employer_esi'], created_by=request.user)
                    messages.success(request, f'Offer saved for {name}.')
                    return redirect('adv_ctc')
    form = {'title': 'Annual CTC to monthly salary', 'button': 'Calculate', 'method': 'post', 'fields': [
        {'label': 'Annual CTC', 'name': 'annual', 'type': 'number', 'value': values['annual']}, {'label': 'Basic % of gross', 'name': 'basic_pct', 'type': 'number', 'value': values['basic_pct']},
        {'label': 'HRA % of basic', 'name': 'hra_pct', 'type': 'number', 'value': values['hra_pct']}, {'label': 'Conveyance (monthly)', 'name': 'conveyance', 'type': 'number', 'value': values['conveyance']},
        {'label': 'Candidate (to save)', 'name': 'candidate', 'value': values['candidate']}]}
    tables = []
    if result:
        r = result
        tables.append({'title': 'Monthly breakup', 'note': 'Gross + employer contributions = CTC. PF, ESI and the limits are the rates in force today.',
                       'headers': ['Item', 'Monthly', 'Yearly'], 'rows': [[n, f'{v:,.2f}', f'{v * 12:,.2f}'] for n, v in (
                           ('Basic', r['basic']), ('HRA', r['hra']), ('Conveyance', r['conveyance']), ('Special allowance', r['special']), ('Gross salary', r['gross']),
                           ('Employer PF', r['employer_pf']), ('EDLI and admin charges', r['edli_admin']), ('Employer ESI', r['employer_esi']),
                           ('Cost to company', r['monthly_ctc']), ('Employee PF', r['employee_pf']), ('Employee ESI', r['employee_esi']), ('Approx. take-home before tax and PT', r['take_home']))]})
        save = {'title': 'Save this as an offer', 'button': 'Save offer', 'fields': [{'label': 'Candidate', 'name': 'candidate', 'value': values['candidate']}],
                'hidden': {'act': 'save', 'annual': values['annual'], 'basic_pct': values['basic_pct'], 'hra_pct': values['hra_pct'], 'conveyance': values['conveyance']}}
    forms = [form] + ([save] if result else [])
    saved = [[o.candidate, f'{o.annual_ctc:,.2f}', f'{o.basic:,.2f}', f'{o.hra:,.2f}', f'{o.conveyance:,.2f}', f'{o.special_allowance:,.2f}', o.created_at.strftime('%d %b %Y'),
              {'post': {'act': 'delete', 'id': o.pk}, 'label': 'Delete'}] for o in CtcOffer.objects.filter(company=company)[:50]]
    tables.append({'title': 'Saved offers', 'headers': ['Candidate', 'Annual CTC', 'Basic', 'HRA', 'Conveyance', 'Special', 'Saved', ''], 'rows': saved})
    return _page(request, 'CTC calculator', 'Type the annual CTC and get the monthly salary breakup with employer contributions.', forms=forms, tables=tables)


# ------------------------------------------------------------------ branch payroll
def _branch_of(allocations, emp_id):
    return allocations.get(emp_id)


def branch_rows(company, run):
    from .org_models import EmployeeAllocation
    from .reports import employer_esi, employer_pf, employer_rates
    alloc = {a.employee_id: (a.branch.name if a.branch_id else None) for a in EmployeeAllocation.objects.filter(employee__company=company).select_related('branch')}
    rates = employer_rates(company)
    groups = defaultdict(lambda: {'count': 0, 'earnings': ZERO, 'deductions': ZERO, 'net': ZERO, 'employer': ZERO})
    detail = defaultdict(list)
    for l in PayrollRunLine.objects.filter(payroll_run=run, employee__company=company).select_related('employee').order_by('employee__employee_code') if run else []:
        name = alloc.get(l.employee_id) or 'No branch'
        g = groups[name]
        er = employer_pf(l, rates) + employer_esi(l, rates)
        g['count'] += 1
        g['earnings'] += l.total_earnings
        g['deductions'] += l.total_deductions
        g['net'] += l.net_pay
        g['employer'] += er
        detail[name].append((l.employee.employee_code, l.employee.full_name, l.total_earnings, l.total_deductions, l.net_pay, er))
    return groups, detail


@company_owner_required
def branch_payroll(request):
    company = request.user.company
    runs = list(PayrollRun.objects.filter(company=company).exclude(status='DRAFT').order_by('-created_at', '-id')[:36])
    run = next((r for r in runs if str(r.pk) == request.GET.get('run')), runs[0] if runs else None)
    groups, detail = branch_rows(company, run)
    pick = request.GET.get('branch', '')
    if request.GET.get('export') == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = 'attachment; filename="branch_payroll.csv"'
        w = csv.writer(resp)
        w.writerow(['Branch', 'Code', 'Employee', 'Total earnings', 'Total deductions', 'Net pay', 'Employer PF and ESI'])
        for b in sorted(detail):
            if pick and b != pick:
                continue
            for row in detail[b]:
                w.writerow([b, row[0], row[1], row[2], row[3], row[4], row[5]])
        return resp
    form = {'title': 'Payroll month', 'method': 'get', 'button': 'Show', 'fields': [
        {'label': 'Payroll run', 'name': 'run', 'value': run.pk if run else '', 'options': [(r.pk, r.month) for r in runs]},
        {'label': 'Branch', 'name': 'branch', 'value': pick, 'options': [('', 'All branches')] + [(b, b) for b in sorted(groups)]}]}
    rows = [[b, g['count'], f'{g["earnings"]:,.2f}', f'{g["deductions"]:,.2f}', f'{g["net"]:,.2f}', f'{g["employer"]:,.2f}', f'{g["earnings"] + g["employer"]:,.2f}']
            for b, g in sorted(groups.items())]
    tables = [{'title': f'Payroll by branch{" - " + run.month if run else ""}', 'note': 'Branch comes from the employee allocation (Organization > Branches).',
               'headers': ['Branch', 'Employees', 'Total earnings', 'Total deductions', 'Net pay', 'Employer PF and ESI', 'Cost to company'], 'rows': rows}]
    shown = [b for b in sorted(detail) if not pick or b == pick]
    for b in shown:
        tables.append({'title': f'{b} - employees', 'headers': ['Code', 'Employee', 'Total earnings', 'Total deductions', 'Net pay', 'Employer PF and ESI'],
                       'rows': [[c, n, f'{e:,.2f}', f'{d:,.2f}', f'{nt:,.2f}', f'{er:,.2f}'] for c, n, e, d, nt, er in detail[b]]})
    qs = f'?run={run.pk}&export=csv' + (f'&branch={pick}' if pick else '') if run else ''
    return _page(request, 'Branch payroll', 'Payroll cost of each branch for a payroll month, with the employees of every branch.', forms=[form], tables=tables,
                 downloads=[{'label': 'Download CSV', 'url': request.path + qs}] if run else [])


# ------------------------------------------------------------------ anomaly detection (registered as a report)
def find_anomalies(company, run, threshold=Decimal('20')):
    out = []
    if run is None:
        return out
    lines = list(PayrollRunLine.objects.filter(payroll_run=run, employee__company=company).select_related('employee'))
    prev_run = (PayrollRun.objects.filter(company=company).exclude(status='DRAFT').exclude(pk=run.pk).filter(created_at__lt=run.created_at).order_by('-created_at', '-id').first())
    prev = {l.employee_id: l for l in PayrollRunLine.objects.filter(payroll_run=prev_run)} if prev_run else {}
    for l in lines:
        e = l.employee
        tag = (e.employee_code, e.full_name)
        if l.net_pay <= 0:
            out.append(('High', *tag, 'Net pay is zero or negative', f'Net pay {l.net_pay:,.2f}'))
        p = prev.get(l.employee_id)
        if p:
            for label, new, old in (('Total earnings', l.total_earnings, p.total_earnings), ('Total deductions', l.total_deductions, p.total_deductions), ('Net pay', l.net_pay, p.net_pay)):
                if old and old > 0:
                    chg = (new - old) * 100 / old
                    if abs(chg) >= threshold:
                        out.append(('High' if abs(chg) >= threshold * 2 else 'Medium', *tag, f'{label} changed by {chg:+.1f}%', f'{old:,.2f} -> {new:,.2f} (against {prev_run.month})'))
        elif prev_run:
            out.append(('Low', *tag, 'Not in the previous payroll run', 'New joiner, or was not paid last month'))
    for p_emp_id, p in prev.items():
        if p_emp_id not in {l.employee_id for l in lines}:
            out.append(('Low', p.employee.employee_code, p.employee.full_name, 'Paid last month but not in this run', prev_run.month))
    emps = Employee.objects.filter(company=company, employment_status='ACTIVE')
    seen = defaultdict(list)
    for e in emps:
        if e.bank_account_no:
            seen[e.bank_account_no.strip()].append(e)
    for acc, group in seen.items():
        if len(group) > 1:
            for e in group:
                out.append(('High', e.employee_code, e.full_name, 'Same bank account as another employee', ', '.join(x.employee_code for x in group if x.pk != e.pk)))
    pans = defaultdict(list)
    for e in emps:
        if e.pan_number:
            pans[e.pan_number.strip().upper()].append(e)
    for group in pans.values():
        if len(group) > 1:
            for e in group:
                out.append(('Medium', e.employee_code, e.full_name, 'Same PAN as another employee', ', '.join(x.employee_code for x in group if x.pk != e.pk)))
    order = {'High': 0, 'Medium': 1, 'Low': 2}
    out.sort(key=lambda r: (order[r[0]], r[1]))
    return out


def register_reports():
    from .reports import REPORTS, report, T, _d
    if 'anomalies' in REPORTS:
        return

    @report('anomalies', 'Payroll Anomaly Report', 'rep_anomalies', 'Unusual pay: big jumps against last month, zero or negative net pay, shared bank accounts and PANs.')
    def r_anomalies(c):
        cols = [('level', 'Level', T), ('code', 'Code', T), ('name', 'Employee', T), ('issue', 'What looks wrong', T), ('detail', 'Detail', T)]
        rows = [{'level': a[0], 'code': a[1], 'name': a[2], 'issue': a[3], 'detail': a[4]} for a in find_anomalies(c['company'], c['run'])]
        return cols, rows, {}, ['A jump of 20% or more against the previous run is flagged (40% or more is High). Check each flag, then approve the payroll.']

    prev = REPORTS['branch-wise']['func']

    @report('branch-wise', 'Branch-Wise Payroll', 'rep_branch_wise', 'Payroll cost split by branch.')
    def r_branch_wise(c):
        from .reports import I, M, _pct, totals_of
        groups, _detail = branch_rows(c['company'], c['run'])
        if not any(b != 'No branch' for b in groups):
            return prev(c)                                  # no branch allocated yet: keep the location / department split
        cols = [('group', 'Branch', T), ('count', 'Employees', I), ('earnings', 'Total earnings', M), ('deductions', 'Total deductions', M), ('net', 'Net pay', M),
                ('employer', 'Employer PF and ESI', M), ('share', 'Share of earnings %', 'pct')]
        total = sum((g['earnings'] for g in groups.values()), ZERO)
        rows = [{'group': b, 'count': g['count'], 'earnings': g['earnings'], 'deductions': g['deductions'], 'net': g['net'], 'employer': g['employer'],
                 'share': _pct(g['earnings'], total)} for b, g in sorted(groups.items())]
        totals = totals_of(rows, ['earnings', 'deductions', 'net', 'employer'])
        totals['count'] = sum(r['count'] for r in rows)
        return cols, rows, totals, []


# ------------------------------------------------------------------ API keys and the API
def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


@company_owner_required
def api_keys(request):
    company = request.user.company
    fresh = None
    if request.method == 'POST':
        act = request.POST.get('act')
        if act == 'create':
            name = (request.POST.get('name') or '').strip()[:80]
            if not name:
                messages.error(request, 'Give the key a name, for example "Attendance system".')
            else:
                key = 'npk_' + secrets.token_urlsafe(32)
                ApiKey.objects.create(company=company, name=name, prefix=key[:8], key_hash=_hash(key), can_write=request.POST.get('can_write') == 'yes')
                log_action(request, 'CREATE', None, details=f'API key "{name}" created')
                fresh = key
        elif act == 'revoke':
            ApiKey.objects.filter(pk=request.POST.get('id') or 0, company=company).update(active=False)
            messages.success(request, 'Key revoked. It stops working at once.')
            return redirect('adv_api_keys')
    form = {'title': 'New API key', 'button': 'Create key', 'fields': [{'label': 'Name', 'name': 'name'},
            {'label': 'Can push attendance', 'name': 'can_write', 'options': [('no', 'No - read only'), ('yes', 'Yes')]}]}
    tables = []
    alerts = []
    if fresh:
        tables.append({'title': 'Copy your key now - it is shown only once', 'note': 'Send it as  Authorization: Bearer <key>',
                       'headers': ['Key'], 'rows': [[fresh]]})
    rows = [[k.name, k.prefix + '...', 'Read and push attendance' if k.can_write else 'Read only', 'Active' if k.active else 'Revoked',
             k.last_used.strftime('%d %b %Y %H:%M') if k.last_used else 'Never used', ({'post': {'act': 'revoke', 'id': k.pk}, 'label': 'Revoke'} if k.active else '')]
            for k in ApiKey.objects.filter(company=company)]
    tables.append({'title': 'Your keys', 'headers': ['Name', 'Starts with', 'Access', 'Status', 'Last used', ''], 'rows': rows})
    tables.append({'title': 'Endpoints', 'note': 'All return JSON. Keys only see your own company.', 'headers': ['Method', 'Address', 'What it does'], 'rows': [
        ['GET', '/api/v1/employees/', 'Employee list: code, name, department, designation, status, branch'],
        ['GET', '/api/v1/payroll-summary/?month=August 2026', 'Totals of a payroll month: employees, earnings, deductions, net pay'],
        ['POST', '/api/v1/attendance/', 'Push attendance. Body: {"records":[{"employee_code":"E001","date":"2026-12-01","status":"PRESENT","check_in":"09:30","check_out":"18:30"}]}  (needs a key with push access)']]})
    return _page(request, 'API integration', 'Let your attendance system or HRMS read employees and payroll totals, or push attendance.', forms=[form], tables=tables)


def _auth(request):
    h = request.META.get('HTTP_AUTHORIZATION', '')
    if not h.startswith('Bearer '):
        return None
    key = ApiKey.objects.filter(key_hash=_hash(h[7:].strip()), active=True).select_related('company').first()
    if key:
        ApiKey.objects.filter(pk=key.pk).update(last_used=timezone.now())
    return key


def _denied():
    return JsonResponse({'ok': False, 'error': 'Not authorised.'}, status=401)


@csrf_exempt
def api_employees(request):
    key = _auth(request)
    if not key:
        return _denied()
    if request.method != 'GET':
        return JsonResponse({'ok': False, 'error': 'Use GET.'}, status=405)
    from .org_models import EmployeeAllocation
    alloc = {a.employee_id: a.branch.name for a in EmployeeAllocation.objects.filter(employee__company=key.company, branch__isnull=False).select_related('branch')}
    data = [{'code': e.employee_code, 'name': e.full_name, 'department': e.department, 'designation': e.designation, 'status': e.employment_status,
             'branch': alloc.get(e.pk, ''), 'date_of_joining': e.date_of_joining.isoformat() if e.date_of_joining else None}
            for e in Employee.objects.filter(company=key.company).order_by('employee_code')]
    return JsonResponse({'ok': True, 'count': len(data), 'employees': data})


@csrf_exempt
def api_payroll_summary(request):
    key = _auth(request)
    if not key:
        return _denied()
    month = (request.GET.get('month') or '').strip()
    runs = PayrollRun.objects.filter(company=key.company).exclude(status='DRAFT')
    run = runs.filter(month__iexact=month).first() if month else runs.order_by('-created_at', '-id').first()
    if run is None:
        return JsonResponse({'ok': False, 'error': 'No payroll run found for that month.'}, status=404)
    lines = PayrollRunLine.objects.filter(payroll_run=run)
    from django.db.models import Count, Sum
    tot = lines.aggregate(n=Count('id'), e=Sum('total_earnings'), d=Sum('total_deductions'), net=Sum('net_pay'))
    return JsonResponse({'ok': True, 'month': run.month, 'status': run.status, 'employees': tot['n'] or 0, 'total_earnings': str(q(tot['e'] or 0)),
                         'total_deductions': str(q(tot['d'] or 0)), 'net_pay': str(q(tot['net'] or 0))})


@csrf_exempt
def api_attendance(request):
    key = _auth(request)
    if not key:
        return _denied()
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Use POST.'}, status=405)
    if not key.can_write:
        return JsonResponse({'ok': False, 'error': 'This key is read only.'}, status=403)
    if len(request.body) > 1_000_000:
        return JsonResponse({'ok': False, 'error': 'The request is too large.'}, status=413)
    try:
        records = json.loads(request.body or b'{}').get('records')
    except (ValueError, AttributeError):
        records = None
    if not isinstance(records, list) or len(records) > 2000:
        return JsonResponse({'ok': False, 'error': 'Send {"records": [...]} with up to 2000 records.'}, status=400)
    emps = {e.employee_code: e for e in Employee.objects.filter(company=key.company)}
    saved, errors = 0, []
    valid = dict(Attendance.STATUS_CHOICES)
    for i, r in enumerate(records):
        if not isinstance(r, dict):
            errors.append(f'Record {i + 1}: not an object')
            continue
        emp, day, status = emps.get(str(r.get('employee_code', ''))), _day(str(r.get('date', ''))), str(r.get('status', 'PRESENT')).upper()
        times = {}
        for f in ('check_in', 'check_out'):
            if r.get(f):
                try:
                    times[f] = datetime.time.fromisoformat(str(r[f])[:8])
                except ValueError:
                    emp = None
        if emp is None or day is None or status not in valid:
            errors.append(f'Record {i + 1}: unknown employee, bad date, status or time')
            continue
        Attendance.objects.update_or_create(employee=emp, date=day, defaults={'status': status, **times})
        saved += 1
    return JsonResponse({'ok': not errors, 'saved': saved, 'errors': errors[:50]}, status=200 if not errors else 207)


urlpatterns = [
    path('hr/variable-pay/', variable_pay, name='adv_variable_pay'),
    path('hr/ctc-calculator/', ctc_calculator, name='adv_ctc'),
    path('hr/branch-payroll/', branch_payroll, name='adv_branch_payroll'),
    path('hr/api-keys/', api_keys, name='adv_api_keys'),
    path('api/v1/employees/', api_employees, name='api_employees'),
    path('api/v1/payroll-summary/', api_payroll_summary, name='api_payroll_summary'),
    path('api/v1/attendance/', api_attendance, name='api_attendance'),
]
