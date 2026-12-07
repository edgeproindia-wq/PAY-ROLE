"""Statutory compliance, phases 2-8: challans and due dates, exception alerts, ECR / ESI files, state-wise PT and LWF,
gratuity, bonus, minimum wages, registers and reports, and the tax-year (TDS) projection.

Nothing here has a built-in rate in the calculation: every percentage, limit, day and slab is an effective-dated row
(Settings > Statutory Rates, or the state / tax-year tables on the pages below)."""
import calendar
import csv
import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from .audit import log_action
from .models import Employee, PayrollRun, PayrollRunLine, SalaryStructure
from .models_statutory2 import (CompanyStatutory, EmployeeStatutory, LWFRate, MinimumWage, StatePTSlab, StatutoryChallan,
                                TaxYearRule)
from .permissions import company_owner_required
from .statutory_rules import employee_contributions, value_on

D0 = Decimal('0')
KINDS = ['PF', 'ESI', 'PT', 'TDS', 'LWF']
MONEY = Decimal('0.01')


def q(v):
    return Decimal(v).quantize(MONEY, rounding=ROUND_HALF_UP)


def dec(text, default=None):
    try:
        return Decimal(str(text).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        return default


def need(post, name, allow_blank_zero=False):
    """A required number from the form; a bad or empty entry raises ValueError so nothing is saved."""
    raw = (post.get(name) or '').strip()
    if not raw and allow_blank_zero:
        return D0
    v = dec(raw)
    if v is None or v < 0:
        raise ValueError(name)
    return v


def parse_day(text):
    try:
        return datetime.date.fromisoformat((text or '').strip())
    except ValueError:
        return None


def month_range(request, key='month'):
    raw = request.GET.get(key) or request.POST.get(key) or ''
    try:
        y, m = [int(x) for x in raw.split('-')]
        start = datetime.date(y, m, 1)
    except (ValueError, TypeError):
        t = timezone.localdate()
        prev = (t.replace(day=1) - datetime.timedelta(days=1))
        start = prev.replace(day=1)                      # default: last completed month
    return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])


def next_month(d):
    return (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def fy_of(day):
    y = day.year if day.month >= 4 else day.year - 1
    return y


def company_of(request):
    return request.user.company


def lines_for(company, start):
    runs = PayrollRun.objects.filter(company=company, month=start.strftime('%B %Y'), status__in=('APPROVED', 'RELEASED'))
    return list(PayrollRunLine.objects.filter(payroll_run__in=runs).select_related('employee'))


def state_of(emp, profiles, cs):
    p = profiles.get(emp.pk)
    return ((p.state if p and p.state else (cs.state if cs else '')) or '').strip()


def profiles_of(company):
    return {p.employee_id: p for p in EmployeeStatutory.objects.filter(employee__company=company)}


def company_profile(company):
    return CompanyStatutory.objects.filter(company=company).first()


# ------------------------------------------------------------------ due dates and amounts
def due_date(kind, month_start):
    nxt = next_month(month_start)
    day = int(value_on('DUE_' + kind, nxt))
    return nxt.replace(day=max(1, min(day, calendar.monthrange(nxt.year, nxt.month)[1])))


def lwf_for(company, emp_state, day):
    return LWFRate.objects.filter(company=company, state__iexact=emp_state, effective_from__lte=day).order_by('-effective_from').first()


def lwf_amounts(company, start, end, lines=None):
    cs = company_profile(company)
    if not cs or not cs.lwf_applicable:
        return D0, D0
    profiles = profiles_of(company)
    ee = er = D0
    for l in (lines if lines is not None else lines_for(company, start)):
        rate = lwf_for(company, state_of(l.employee, profiles, cs), end)
        if rate and end.month in rate.month_numbers():
            ee += rate.employee_amount
            er += rate.employer_amount
    return ee, er


def amounts_for(company, start, end):
    """What is payable to each authority for this wage month, from the approved / released payroll."""
    lines = lines_for(company, start)
    out = {k: D0 for k in KINDS}
    for l in lines:
        c = employee_contributions(l.basic, l.gross_salary, start, end, company)
        if l.pf:
            out['PF'] += l.pf + c['pf_employer'] + c['edli'] + c['admin']
        if l.esi:
            out['ESI'] += l.esi + c['esi_employer']
        out['PT'] += l.professional_tax
        out['TDS'] += l.tds
    ee, er = lwf_amounts(company, start, end, lines)
    out['LWF'] = ee + er
    return {k: q(v) for k, v in out.items()}, bool(lines)


def obligations(company, months):
    today = timezone.localdate()
    paid = {(c.kind, c.month): c for c in StatutoryChallan.objects.filter(company=company, month__in=months)}
    rows = []
    for m in months:
        end = m.replace(day=calendar.monthrange(m.year, m.month)[1])
        amounts, has_run = amounts_for(company, m, end)
        for kind in KINDS:
            ch = paid.get((kind, m))
            amt = amounts[kind]
            if amt <= 0 and not ch:
                continue
            due = due_date(kind, m)
            got = ch.amount_paid if ch else D0
            if ch and ch.paid_on and got + 1 >= amt:
                status = 'Paid'
            elif ch and got > 0:
                status = 'Part paid'
            elif today > due:
                status = 'Overdue'
            elif (due - today).days <= 7:
                status = 'Due soon'
            else:
                status = 'Upcoming'
            rows.append({'kind': kind, 'month': m, 'due': due, 'amount': amt, 'paid': got, 'status': status, 'challan': ch,
                         'days': (due - today).days})
    return rows


# ------------------------------------------------------------------ exception alerts
def exceptions(company, start, end):
    out = []
    emps = list(Employee.objects.filter(company=company, employment_status='ACTIVE'))
    profiles = profiles_of(company)
    cs = company_profile(company)
    lines = {l.employee_id: l for l in lines_for(company, start)}
    for e in emps:
        p = profiles.get(e.pk)
        l = lines.get(e.pk)
        if l and l.pf and not (p and p.uan):
            out.append(('High', e.full_name, 'PF is deducted but the UAN is missing, so the ECR cannot include this person.'))
        if l and l.esi and not (p and p.esi_ip):
            out.append(('High', e.full_name, 'ESI is deducted but the ESI IP number is missing.'))
        if l and l.tds and not e.pan_number:
            out.append(('High', e.full_name, 'TDS is deducted but the PAN is missing (higher TDS rate applies without PAN).'))
        if l:
            c = employee_contributions(l.basic, l.gross_salary, start, end, company)
            if abs(c['pf_employee'] - l.pf) > 1:
                out.append(('Medium', e.full_name, f'PF on the payslip (Rs {l.pf}) differs from the rate-table figure (Rs {c["pf_employee"]}).'))
            if c['esi_eligible'] and not l.esi:
                out.append(('Medium', e.full_name, 'Gross is within the ESI limit but no ESI was deducted.'))
            if not c['esi_eligible'] and l.esi:
                out.append(('Medium', e.full_name, 'ESI was deducted although gross is above the ESI limit.'))
        st = state_of(e, profiles, cs)
        if not st:
            out.append(('Low', e.full_name, 'No work state set, so state PT / LWF / minimum wage cannot be applied.'))
    for r in obligations(company, [start]):
        if r['status'] == 'Overdue':
            out.append(('High', r['kind'], f'{r["kind"]} for {start:%B %Y} (Rs {r["amount"]}) was due on {r["due"]:%d %b %Y} and is not paid.'))
        elif r['status'] == 'Due soon':
            out.append(('Medium', r['kind'], f'{r["kind"]} for {start:%B %Y} (Rs {r["amount"]}) is due on {r["due"]:%d %b %Y}.'))
    for row in minwage_rows(company, end):
        if row['status'] == 'Below minimum wage':
            out.append(('High', row['name'], f'Gross Rs {row["gross"]} is below the minimum wage Rs {row["minimum"]} for {row["state"]} / {row["zone"]} / {row["category"]}.'))
    return out


# ------------------------------------------------------------------ minimum wages, gratuity, bonus
def minimum_for(company, state, category, day, zone=''):
    """The minimum wage for the state, skill category and zone on this day. A row for the exact zone wins over a row for every zone."""
    rows = MinimumWage.objects.filter(company=company, state__iexact=state, category=category, effective_from__lte=day)
    exact = rows.filter(zone__iexact=zone).order_by('-effective_from').first() if zone else None
    return exact or rows.filter(zone='').order_by('-effective_from').first()


def minwage_rows(company, day):
    cs = company_profile(company)
    profiles = profiles_of(company)
    structures = {s.employee_id: s for s in SalaryStructure.objects.filter(employee__company=company)}
    rows = []
    for e in Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code'):
        s = structures.get(e.pk)
        if not s:
            continue
        st, p = state_of(e, profiles, cs), profiles.get(e.pk)
        cat = p.skill_category if p else ''
        zone = (p.zone if p else '').strip()
        mw = minimum_for(company, st, cat, day, zone) if st and cat else None
        if mw is None:
            status, minimum = 'Not configured', None
        else:
            minimum = mw.monthly_amount
            status = 'Below minimum wage' if s.gross_salary < minimum else 'OK'
        rows.append({'zone': zone or '-', 'name': e.full_name, 'code': e.employee_code, 'state': st or '-', 'category': dict(EmployeeStatutory.CATEGORY_CHOICES).get(cat, '-') or '-',
                     'minimum': minimum, 'gross': s.gross_salary, 'status': status})
    return rows


def gratuity_rows(company, as_of):
    structures = {s.employee_id: s for s in SalaryStructure.objects.filter(employee__company=company)}
    need = value_on('GRAT_YEARS', as_of)
    days, div, cap = value_on('GRAT_DAYS', as_of), value_on('GRAT_DIV', as_of), value_on('GRAT_CAP', as_of)
    rows = []
    for e in Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code'):
        s = structures.get(e.pk)
        if not s:
            continue
        service = Decimal((as_of - e.date_of_joining).days) / Decimal('365.25')
        whole = int(service)
        counted = whole + (1 if service - whole > Decimal('0.5') else 0)       # more than 6 months counts as a full year
        eligible = service >= need
        amount = min(q(s.basic * days / div * counted), cap) if eligible else D0
        accrued = min(q(s.basic * days / div * counted), cap)
        rows.append({'name': e.full_name, 'code': e.employee_code, 'joined': e.date_of_joining, 'service': q(service), 'counted': counted,
                     'basic': s.basic, 'eligible': eligible, 'payable': amount, 'accrued': accrued})
    return rows, need


def bonus_rows(company, fy, pct):
    start, end = datetime.date(fy, 4, 1), datetime.date(fy + 1, 3, 31)
    elig, calc = value_on('BONUS_ELIG', end), value_on('BONUS_CALC', end)
    structures = {s.employee_id: s for s in SalaryStructure.objects.filter(employee__company=company)}
    cs, profiles = company_profile(company), profiles_of(company)
    rows = []
    for e in Employee.objects.filter(company=company).order_by('employee_code'):
        s = structures.get(e.pk)
        if not s:
            continue
        from_day = max(start, e.date_of_joining)
        months = max(0, (end.year - from_day.year) * 12 + end.month - from_day.month + 1) if from_day <= end else 0
        mw = None
        p = profiles.get(e.pk)
        if p and p.skill_category:
            mw = minimum_for(company, state_of(e, profiles, cs), p.skill_category, end, (p.zone or '').strip())
        ceiling = max(calc, mw.monthly_amount) if mw else calc
        eligible = s.basic <= elig and months > 0
        wage = min(s.basic, ceiling)
        amount = q(wage * months * pct / 100) if eligible else D0
        rows.append({'name': e.full_name, 'code': e.employee_code, 'basic': s.basic, 'months': months, 'wage': wage,
                     'eligible': eligible, 'amount': amount})
    return rows, elig, calc


# ------------------------------------------------------------------ files and reports
def ecr_rows(company, start, end):
    profiles = profiles_of(company)
    rows, missing = [], []
    for l in lines_for(company, start):
        if not l.pf:
            continue
        p = profiles.get(l.employee_id)
        c = employee_contributions(l.basic, l.gross_salary, start, end, company)
        if not (p and p.uan):
            missing.append(l.employee.full_name)
            continue
        wages = int(c['pf_wages'].quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        eps = int(c['eps'].quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        ee = int(l.pf.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        er_total = int(c['pf_employer'].quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        rows.append([p.uan, l.employee.full_name, int(l.gross_salary), wages, wages, wages, ee, eps, er_total - eps, int(l.lop_days), 0])
    return rows, missing


def esi_rows(company, start, end):
    profiles = profiles_of(company)
    rows, missing = [], []
    for l in lines_for(company, start):
        if not l.esi:
            continue
        p = profiles.get(l.employee_id)
        c = employee_contributions(l.basic, l.gross_salary, start, end, company)
        if not (p and p.esi_ip):
            missing.append(l.employee.full_name)
            continue
        days = max(0, calendar.monthrange(start.year, start.month)[1] - int(l.lop_days))
        rows.append([p.esi_ip, l.employee.full_name, days, l.total_earnings, l.esi, c['esi_employer']])
    return rows, missing


def attendance_report(company, months):
    """Attendance register: counts per employee over the months, and one code per day (P, H half day, A, L, WO weekly off, HO holiday)
    when a single month is chosen."""
    from .attendance_control import Rules, employee_month, month_bounds
    from .models import Attendance
    rules = Rules(company)
    emps = list(Employee.objects.filter(company=company).order_by('employee_code'))
    single = len(months) == 1
    codes = {'PRESENT': 'P', 'HALF_DAY': 'H', 'ABSENT': 'A', 'LEAVE': 'L'}
    days = calendar.monthrange(months[0].year, months[0].month)[1] if single else 0
    headers = ['Code', 'Employee', 'Present', 'Absent', 'Leave', 'Weekly off', 'Holiday', 'Late', 'Overtime hours'] + ([str(d) for d in range(1, days + 1)] if single else [])
    rows = []
    for e in emps:
        tot = {'present': D0, 'absent': 0, 'leave': 0, 'weekly_off': 0, 'holiday': 0, 'late': 0, 'ot_min': 0}
        daily = []
        for m in months:
            start, end = month_bounds(m.year, m.month)
            if e.date_of_joining > end:
                continue
            recs = {a.date: a for a in Attendance.objects.filter(employee=e, date__range=(start, end))}
            s = employee_month(e, start, end, rules, recs)
            for k in tot:
                tot[k] += s[k]
            if single:
                for n in range(1, days + 1):
                    d = start.replace(day=n)
                    rec = recs.get(d)
                    if d < e.date_of_joining:
                        daily.append('')
                    elif rec:
                        daily.append(codes.get(rec.status, '?'))
                    else:
                        daily.append({'WEEKLY_OFF': 'WO', 'HOLIDAY': 'HO'}.get(rules.kind(e, d), '-'))
        if single and not daily:
            continue
        if not single and not any(tot.values()):
            continue
        rows.append([e.employee_code, e.full_name, tot['present'], tot['absent'], tot['leave'], tot['weekly_off'], tot['holiday'], tot['late'], round(tot['ot_min'] / 60, 2)] + daily)
    return headers, rows, months


def report_data(company, kind, first, last):
    """(headers, rows) for the registers and reports, totalled across the months first..last (first days)."""
    months, m = [], first
    while m <= last:
        months.append(m)
        m = next_month(m)
    if kind == 'attendance':
        return attendance_report(company, months)
    totals = {}
    for m in months:
        end = m.replace(day=calendar.monthrange(m.year, m.month)[1])
        for l in lines_for(company, m):
            t = totals.setdefault(l.employee_id, {'emp': l.employee, 'n': 0, 'basic': D0, 'gross': D0, 'earn': D0, 'pf': D0, 'esi': D0, 'pt': D0, 'tds': D0, 'ded': D0, 'net': D0, 'pfer': D0, 'esier': D0, 'edli': D0, 'adm': D0})
            c = employee_contributions(l.basic, l.gross_salary, m, end, company)
            t['n'] += 1
            for key, val in (('basic', l.basic), ('gross', l.gross_salary), ('earn', l.total_earnings), ('pf', l.pf), ('esi', l.esi), ('pt', l.professional_tax),
                             ('tds', l.tds), ('ded', l.total_deductions), ('net', l.net_pay)):
                t[key] += val
            if l.pf:
                t['pfer'] += c['pf_employer']; t['edli'] += c['edli']; t['adm'] += c['admin']
            if l.esi:
                t['esier'] += c['esi_employer']
    profiles = profiles_of(company)
    data = sorted(totals.values(), key=lambda t: t['emp'].employee_code)
    if kind == 'wages':
        h = ['Code', 'Employee', 'Months', 'Basic', 'Gross', 'Total earnings', 'Total deductions', 'Net pay']
        rows = [[t['emp'].employee_code, t['emp'].full_name, t['n'], t['basic'], t['gross'], t['earn'], t['ded'], t['net']] for t in data]
    elif kind == 'pf':
        h = ['Code', 'Employee', 'UAN', 'Employee PF', 'Employer PF', 'EDLI', 'Admin charge']
        rows = [[t['emp'].employee_code, t['emp'].full_name, (profiles.get(t['emp'].pk).uan if profiles.get(t['emp'].pk) else ''), q(t['pf']), q(t['pfer']), q(t['edli']), q(t['adm'])] for t in data if t['pf']]
    elif kind == 'esi':
        h = ['Code', 'Employee', 'ESI IP no.', 'Wages', 'Employee ESI', 'Employer ESI']
        rows = [[t['emp'].employee_code, t['emp'].full_name, (profiles.get(t['emp'].pk).esi_ip if profiles.get(t['emp'].pk) else ''), t['earn'], q(t['esi']), q(t['esier'])] for t in data if t['esi']]
    elif kind == 'pt':
        h = ['Code', 'Employee', 'Work state', 'Gross', 'Professional tax']
        cs = company_profile(company)
        rows = [[t['emp'].employee_code, t['emp'].full_name, state_of(t['emp'], profiles, cs) or '-', t['gross'], t['pt']] for t in data if t['pt']]
    else:                                                       # tds
        h = ['Code', 'Employee', 'PAN', 'Gross paid', 'TDS deducted']
        rows = [[t['emp'].employee_code, t['emp'].full_name, t['emp'].pan_number or 'MISSING', t['gross'], t['tds']] for t in data if t['tds']]
    return h, rows, months


REPORTS = [('attendance', 'Attendance register'), ('wages', 'Register of wages'), ('pf', 'PF register / statement'), ('esi', 'ESI register / statement'),
           ('pt', 'Professional tax statement'), ('tds', 'TDS statement (Form 24Q data)')]


def csv_response(name, headers, rows):
    resp = HttpResponse(content_type='text/csv')
    resp['Content-Disposition'] = f'attachment; filename="{name}.csv"'
    w = csv.writer(resp)
    w.writerow(headers)
    w.writerows(rows)
    return resp


# ------------------------------------------------------------------ views
def _nav():
    return [('Compliance Center', 'stat_center'), ('PF / ESI files', 'stat_files'), ('State PT, LWF and minimum wages', 'stat_state_rates'),
            ('Gratuity', 'stat_gratuity'), ('Bonus', 'stat_bonus'), ('Registers and reports', 'stat_reports'), ('TDS and tax year', 'stat_tds'),
            ('Employee statutory details', 'stat_profiles'), ('Statutory Rates (dated)', 'statutory_rules')]


def _page(request, title, subtitle, **ctx):
    from django.urls import reverse
    nav = [(label, reverse(name)) for label, name in _nav()]
    base = {'title': title, 'subtitle': subtitle, 'nav': nav, 'forms': [], 'tables': [], 'downloads': [], 'alerts': []}
    base.update(ctx)
    return render(request, 'statutory2/page.html', base)


def _log(request, action, obj, text):
    try:
        log_action(request, action, obj, details=text)
    except Exception:
        pass


@company_owner_required
def center(request):
    company = company_of(request)
    today = timezone.localdate()
    start, end = month_range(request)
    if request.method == 'POST':
        act = request.POST.get('act')
        if act == 'pay':
            kind, m, paid_on, amt = request.POST.get('kind'), parse_day(request.POST.get('month') + '-01'), parse_day(request.POST.get('paid_on')), dec(request.POST.get('amount'))
            if kind not in KINDS or not m or not paid_on or amt is None or amt <= 0:
                messages.error(request, 'Choose the type and month, then enter the date paid and the amount.')
            else:
                ch, _ = StatutoryChallan.objects.update_or_create(company=company, kind=kind, month=m, defaults={
                    'amount_paid': q(amt), 'paid_on': paid_on, 'reference': (request.POST.get('reference') or '')[:60], 'note': (request.POST.get('note') or '')[:200]})
                _log(request, 'UPDATE', ch, f'Challan recorded: {kind} {m:%b %Y} Rs {amt}')
                messages.success(request, f'Recorded: {kind} for {m:%B %Y}, Rs {q(amt):,}.')
        elif act == 'unpay':
            ch = StatutoryChallan.objects.filter(company=company, pk=request.POST.get('pk') or 0).first()
            if ch:
                _log(request, 'DELETE', ch, f'Challan entry removed: {ch.kind} {ch.month:%b %Y}')
                ch.delete()
                messages.success(request, 'Payment entry removed.')
        return redirect('stat_center')
    months = []
    m = today.replace(day=1)
    for _ in range(4):
        months.append(m)
        m = (m - datetime.timedelta(days=1)).replace(day=1)
    rows = obligations(company, months)
    due_rows = [[r['kind'], f'{r["month"]:%B %Y}', f'{r["due"]:%d %b %Y}', f'{r["amount"]:,}', f'{r["paid"]:,}', r['status'] +
                 (f' ({-r["days"]} days late)' if r['status'] == 'Overdue' else ''), {'post': {'act': 'unpay', 'pk': r['challan'].pk}, 'label': 'Remove entry'} if r['challan'] else ''] for r in rows]
    alerts = exceptions(company, *month_range(request))
    pay_form = {'title': 'Record a challan payment', 'button': 'Save payment', 'hidden': {'act': 'pay'}, 'fields': [
        {'name': 'kind', 'label': 'Type', 'options': [(k, dict(StatutoryChallan.KIND_CHOICES)[k]) for k in KINDS]},
        {'name': 'month', 'label': 'Wage month', 'type': 'month', 'value': start.strftime('%Y-%m')},
        {'name': 'paid_on', 'label': 'Date paid', 'type': 'date', 'value': today.isoformat()},
        {'name': 'amount', 'label': 'Amount paid (Rs)', 'type': 'number'},
        {'name': 'reference', 'label': 'Challan / TRRN / CRN no.'}]}
    return _page(request, 'Compliance Center', 'Due dates, challan tracking and exception alerts. Due days come from Statutory Rates, so a change in the law is a new dated row, not a code change.',
                 forms=[pay_form], alerts=alerts, alert_month=f'{start:%B %Y}',
                 tables=[{'title': 'Statutory payments', 'headers': ['Type', 'Wage month', 'Due date', 'Payable (Rs)', 'Paid (Rs)', 'Status', ''], 'rows': due_rows,
                          'note': 'Payable comes from approved or released payroll. The amount for PF includes the employer share, EDLI and admin charge.'}])


@company_owner_required
def files(request):
    company = company_of(request)
    start, end = month_range(request)
    ecr, miss_pf = ecr_rows(company, start, end)
    esi, miss_esi = esi_rows(company, start, end)
    if request.GET.get('download') == 'ecr':
        body = '\n'.join('#~#'.join(str(x) for x in r) for r in ecr)
        resp = HttpResponse(body, content_type='text/plain')
        resp['Content-Disposition'] = f'attachment; filename="ECR_{start:%Y_%m}.txt"'
        return resp
    if request.GET.get('download') == 'esi':
        return csv_response(f'ESI_contribution_{start:%Y_%m}', ['IP number', 'Employee', 'Days paid', 'Total wages', 'Employee contribution', 'Employer contribution'], esi)
    ym = start.strftime('%Y-%m')
    alerts = [('High', n, 'No UAN, left out of the ECR file.') for n in miss_pf] + [('High', n, 'No ESI IP number, left out of the ESI file.') for n in miss_esi]
    return _page(request, 'PF and ESI files', f'Contribution statements and upload files for {start:%B %Y}, from approved or released payroll. Pick another month with the box.',
                 forms=[{'title': 'Month', 'method': 'get', 'button': 'Show', 'fields': [{'name': 'month', 'label': 'Wage month', 'type': 'month', 'value': ym}]}],
                 alerts=alerts, alert_month=f'{start:%B %Y}',
                 downloads=[{'label': 'Download ECR text file', 'url': f'?month={ym}&download=ecr'}, {'label': 'Download ESI contribution file (CSV)', 'url': f'?month={ym}&download=esi'}],
                 tables=[{'title': 'PF statement (ECR rows)', 'headers': ['UAN', 'Name', 'Gross wages', 'EPF wages', 'EPS wages', 'EDLI wages', 'EPF employee', 'EPS employer', 'EPF diff employer', 'NCP days', 'Refund'], 'rows': ecr,
                          'note': 'Check the file against the EPFO portal template before the first upload; the column order follows the ECR format with #~# separators.'},
                         {'title': 'ESI statement', 'headers': ['IP number', 'Name', 'Days paid', 'Total wages', 'Employee', 'Employer'], 'rows': esi}])


@company_owner_required
def state_rates(request):
    company = company_of(request)
    if request.method == 'POST':
        act = request.POST.get('act')
        state, day = (request.POST.get('state') or '').strip()[:40], parse_day(request.POST.get('effective_from'))
        try:
            if act == 'cs':
                cs, _ = CompanyStatutory.objects.get_or_create(company=company)
                for f in ('state', 'pf_code', 'esi_code', 'pt_reg_no', 'lwf_reg_no', 'tan'):
                    setattr(cs, f, (request.POST.get(f) or '').strip()[:40])
                cs.lwf_applicable = request.POST.get('lwf_applicable') == 'yes'
                cs.save()
                _log(request, 'UPDATE', cs, 'Company statutory details saved')
                messages.success(request, 'Saved.')
            elif act in ('pt', 'lwf', 'mw') and (not state or not day):
                messages.error(request, 'Enter the state and the date it starts from.')
            elif act == 'pt':
                hi = request.POST.get('max_gross', '').strip()
                row = StatePTSlab.objects.create(company=company, state=state, effective_from=day, min_gross=need(request.POST, 'min_gross'), max_gross=need(request.POST, 'max_gross') if hi else None,
                                                 amount=need(request.POST, 'amount'), feb_amount=need(request.POST, 'feb_amount') if request.POST.get('feb_amount', '').strip() else None)
                _log(request, 'CREATE', row, f'State PT slab {state}')
                messages.success(request, 'PT slab added.')
            elif act == 'lwf':
                row = LWFRate.objects.create(company=company, state=state, effective_from=day, employee_amount=need(request.POST, 'employee_amount', True),
                                             employer_amount=need(request.POST, 'employer_amount', True), months=(request.POST.get('months') or '12')[:40])
                _log(request, 'CREATE', row, f'LWF rate {state}')
                messages.success(request, 'LWF rate added.')
            elif act == 'mw':
                cat = request.POST.get('category')
                if cat not in dict(EmployeeStatutory.CATEGORY_CHOICES) or not cat:
                    raise ValueError
                row = MinimumWage.objects.create(company=company, state=state, category=cat, effective_from=day, monthly_amount=need(request.POST, 'monthly_amount'), zone=(request.POST.get('zone') or '').strip()[:20])
                _log(request, 'CREATE', row, f'Minimum wage {state} {cat}')
                messages.success(request, 'Minimum wage added.')
            elif act == 'del':
                model = {'pt': StatePTSlab, 'lwf': LWFRate, 'mw': MinimumWage}.get(request.POST.get('what'))
                row = model.objects.filter(company=company, pk=request.POST.get('pk') or 0).first() if model else None
                if row:
                    _log(request, 'DELETE', row, f'{request.POST.get("what")} row removed')
                    row.delete()
                    messages.success(request, 'Removed.')
        except (ValueError, TypeError, InvalidOperation):
            messages.error(request, 'Some numbers were not valid. Nothing was saved.')
        return redirect('stat_state_rates')
    cs = company_profile(company)
    delete = lambda what, pk: {'post': {'act': 'del', 'what': what, 'pk': pk}, 'label': 'Remove'}
    cs_form = {'title': 'Company statutory details', 'button': 'Save', 'hidden': {'act': 'cs'}, 'fields': [
        {'name': 'state', 'label': 'Registered state', 'value': cs.state if cs else ''}, {'name': 'pf_code', 'label': 'PF establishment code', 'value': cs.pf_code if cs else ''},
        {'name': 'esi_code', 'label': 'ESI code', 'value': cs.esi_code if cs else ''}, {'name': 'pt_reg_no', 'label': 'PT registration no.', 'value': cs.pt_reg_no if cs else ''},
        {'name': 'lwf_reg_no', 'label': 'LWF registration no.', 'value': cs.lwf_reg_no if cs else ''}, {'name': 'tan', 'label': 'TAN', 'value': cs.tan if cs else ''},
        {'name': 'lwf_applicable', 'label': 'LWF applies to us', 'options': [('no', 'No'), ('yes', 'Yes')], 'value': 'yes' if cs and cs.lwf_applicable else 'no'}]}
    pt_form = {'title': 'Add a Professional Tax slab (state-wise, from a date)', 'button': 'Add slab', 'hidden': {'act': 'pt'}, 'fields': [
        {'name': 'state', 'label': 'State'}, {'name': 'effective_from', 'label': 'Starts from', 'type': 'date'}, {'name': 'min_gross', 'label': 'Gross from (Rs)', 'type': 'number'},
        {'name': 'max_gross', 'label': 'Gross up to (blank = and above)', 'type': 'number'}, {'name': 'amount', 'label': 'Monthly tax (Rs)', 'type': 'number'}, {'name': 'feb_amount', 'label': 'February tax (blank = same)', 'type': 'number'}]}
    lwf_form = {'title': 'Add a Labour Welfare Fund rate', 'button': 'Add rate', 'hidden': {'act': 'lwf'}, 'fields': [
        {'name': 'state', 'label': 'State'}, {'name': 'effective_from', 'label': 'Starts from', 'type': 'date'}, {'name': 'employee_amount', 'label': 'Employee share (Rs)', 'type': 'number'},
        {'name': 'employer_amount', 'label': 'Employer share (Rs)', 'type': 'number'}, {'name': 'months', 'label': 'Paid in months (e.g. 6,12)', 'value': '12'}]}
    mw_form = {'title': 'Add a minimum wage', 'button': 'Add', 'hidden': {'act': 'mw'}, 'fields': [
        {'name': 'state', 'label': 'State'}, {'name': 'zone', 'label': 'Zone / area (blank = all)'}, {'name': 'category', 'label': 'Skill category', 'options': EmployeeStatutory.CATEGORY_CHOICES[1:]},
        {'name': 'effective_from', 'label': 'Starts from', 'type': 'date'}, {'name': 'monthly_amount', 'label': 'Monthly minimum (Rs)', 'type': 'number'}]}
    tables = [
        {'title': 'Professional tax slabs', 'headers': ['State', 'From', 'Gross from', 'Gross up to', 'Monthly', 'February', ''],
         'rows': [[s.state, f'{s.effective_from:%d %b %Y}', s.min_gross, s.max_gross or 'and above', s.amount, s.feb_amount if s.feb_amount is not None else '-', delete('pt', s.pk)] for s in StatePTSlab.objects.filter(company=company)],
         'note': 'Where a state has slabs here, payroll uses the set that started most recently on or before the pay month. Otherwise the older company slabs apply.'},
        {'title': 'Labour Welfare Fund rates', 'headers': ['State', 'From', 'Employee', 'Employer', 'Months', ''],
         'rows': [[r.state, f'{r.effective_from:%d %b %Y}', r.employee_amount, r.employer_amount, r.months, delete('lwf', r.pk)] for r in LWFRate.objects.filter(company=company)],
         'note': 'LWF is added to the statutory payable and the challan list. It is not deducted on the payslip yet.'},
        {'title': 'Minimum wages', 'headers': ['State', 'Zone', 'Category', 'From', 'Monthly', ''],
         'rows': [[r.state, r.zone or 'All zones', r.get_category_display(), f'{r.effective_from:%d %b %Y}', r.monthly_amount, delete('mw', r.pk)] for r in MinimumWage.objects.filter(company=company)]}]
    return _page(request, 'State PT, LWF and minimum wages', 'State-wise rates, each with the date it starts. Enter the figures your CA confirms; nothing is built in.', forms=[cs_form, pt_form, lwf_form, mw_form], tables=tables)


@company_owner_required
def profiles(request):
    company = company_of(request)
    emps = list(Employee.objects.filter(company=company).order_by('employee_code'))
    if request.method == 'POST':
        for e in emps:
            p, _ = EmployeeStatutory.objects.get_or_create(employee=e)
            p.uan = (request.POST.get(f'uan_{e.pk}') or '').strip()[:12]
            p.esi_ip = (request.POST.get(f'esi_{e.pk}') or '').strip()[:17]
            p.state = (request.POST.get(f'state_{e.pk}') or '').strip()[:40]
            cat = request.POST.get(f'cat_{e.pk}') or ''
            p.skill_category = cat if cat in dict(EmployeeStatutory.CATEGORY_CHOICES) else ''
            p.zone = (request.POST.get(f'zone_{e.pk}') or '').strip()[:20]
            p.save()
        _log(request, 'UPDATE', company, 'Employee statutory details saved')
        messages.success(request, 'Saved.')
        return redirect('stat_profiles')
    pm = profiles_of(company)
    rows = []
    for e in emps:
        p = pm.get(e.pk)
        rows.append([e.employee_code, e.full_name, {'name': f'uan_{e.pk}', 'value': p.uan if p else ''}, {'name': f'esi_{e.pk}', 'value': p.esi_ip if p else ''},
                     {'name': f'state_{e.pk}', 'value': p.state if p else ''}, {'name': f'cat_{e.pk}', 'value': p.skill_category if p else '', 'options': EmployeeStatutory.CATEGORY_CHOICES}, {'name': f'zone_{e.pk}', 'value': p.zone if p else ''}])
    return _page(request, 'Employee statutory details', 'UAN, ESI IP number, work state and skill category. These feed the ECR file, state PT, LWF and minimum wage checks.',
                 grid={'headers': ['Code', 'Employee', 'UAN', 'ESI IP number', 'Work state (blank = company)', 'Skill category', 'Minimum wage zone'], 'rows': rows, 'button': 'Save all'})


@company_owner_required
def gratuity(request):
    company = company_of(request)
    as_of = parse_day(request.GET.get('as_of')) or timezone.localdate()
    rows, need = gratuity_rows(company, as_of)
    total = sum((r['accrued'] for r in rows), D0)
    return _page(request, 'Gratuity', f'Position as on {as_of:%d %b %Y}. Eligibility years, days per year, divisor and cap are dated rows in Statutory Rates (now {need} years). Last drawn basic is the salary structure basic.',
                 forms=[{'title': 'As on date', 'method': 'get', 'button': 'Show', 'fields': [{'name': 'as_of', 'label': 'Date', 'type': 'date', 'value': as_of.isoformat()}]}],
                 tables=[{'title': 'Gratuity liability', 'headers': ['Code', 'Employee', 'Joined', 'Service (years)', 'Years counted', 'Basic', 'Eligible', 'Payable now', 'Accrued'],
                          'rows': [[r['code'], r['name'], f'{r["joined"]:%d %b %Y}', r['service'], r['counted'], r['basic'], 'Yes' if r['eligible'] else 'No', r['payable'], r['accrued']] for r in rows],
                          'note': f'Total accrued liability Rs {total:,}. Gratuity = basic x days / divisor x years counted, capped.'}])


@company_owner_required
def bonus(request):
    company = company_of(request)
    t = timezone.localdate()
    fy = int(request.GET['fy']) if (request.GET.get('fy') or '').isdigit() else fy_of(t)
    lo, hi = value_on('BONUS_MINP', datetime.date(fy + 1, 3, 31)), value_on('BONUS_MAXP', datetime.date(fy + 1, 3, 31))
    pct = dec(request.GET.get('pct'), lo)
    pct = min(max(pct, lo), hi)
    rows, elig, calc = bonus_rows(company, fy, pct)
    total = sum((r['amount'] for r in rows), D0)
    return _page(request, 'Bonus', f'Statutory bonus for April {fy} to March {fy + 1}. Minimum {lo}% and maximum {hi}% of the bonus wage; eligibility limit Rs {elig:,.0f} and calculation ceiling Rs {calc:,.0f} come from Statutory Rates.',
                 forms=[{'title': 'Year and percentage', 'method': 'get', 'button': 'Calculate', 'fields': [{'name': 'fy', 'label': 'Year starting April', 'type': 'number', 'value': fy}, {'name': 'pct', 'label': 'Bonus %', 'type': 'number', 'value': pct}]}],
                 tables=[{'title': 'Bonus statement', 'headers': ['Code', 'Employee', 'Basic', 'Months', 'Bonus wage / month', 'Eligible', 'Bonus'],
                          'rows': [[r['code'], r['name'], r['basic'], r['months'], r['wage'], 'Yes' if r['eligible'] else 'No', r['amount']] for r in rows], 'note': f'Total bonus Rs {total:,}.'}],
)


@company_owner_required
def minwage(request):
    company = company_of(request)
    day = timezone.localdate()
    rows = minwage_rows(company, day)
    return _page(request, 'Minimum wages check', f'Each employee\'s gross is compared with the minimum wage for their state and skill category on {day:%d %b %Y}. Set the rates under State PT, LWF and minimum wages, and the category under Employee statutory details.',
                 tables=[{'title': 'Check', 'headers': ['Code', 'Employee', 'State', 'Zone', 'Category', 'Minimum', 'Gross', 'Status'],
                          'rows': [[r['code'], r['name'], r['state'], r['zone'], r['category'], r['minimum'] if r['minimum'] is not None else '-', r['gross'], r['status']] for r in rows]}])


@company_owner_required
def reports(request):
    company = company_of(request)
    kind = request.GET.get('report') if request.GET.get('report') in dict(REPORTS) else 'wages'
    period = request.GET.get('period') or 'month'
    start, end = month_range(request)
    first, last = start, start
    if period == 'quarter':
        first = start.replace(month=((start.month - 1) // 3) * 3 + 1)
        last = first
        for _ in range(2):
            last = next_month(last)
    elif period == 'year':                                   # financial year April-March containing the month
        first = datetime.date(fy_of(start), 4, 1)
        last = datetime.date(fy_of(start) + 1, 3, 1)
    headers, rows, months = report_data(company, kind, first, last)
    label = f'{first:%b %Y}' if first == last else f'{first:%b %Y} to {last:%b %Y}'
    if request.GET.get('csv'):
        return csv_response(f'{kind}_{first:%Y_%m}_{last:%Y_%m}', headers, rows)
    ym = start.strftime('%Y-%m')
    return _page(request, 'Statutory registers and reports', f'{dict(REPORTS)[kind]} for {label}. Monthly, quarterly (calendar quarter of the month) or the financial year. Kept as electronic records: download and store them for the period your CA advises.',
                 forms=[{'title': 'Choose report', 'method': 'get', 'button': 'Show', 'fields': [
                     {'name': 'report', 'label': 'Report', 'options': REPORTS, 'value': kind},
                     {'name': 'period', 'label': 'Period', 'options': [('month', 'Monthly'), ('quarter', 'Quarterly'), ('year', 'Annual (financial year)')], 'value': period},
                     {'name': 'month', 'label': 'Month', 'type': 'month', 'value': ym}]}],
                 downloads=[{'label': 'Download CSV', 'url': f'?report={kind}&period={period}&month={ym}&csv=1'}],
                 tables=[{'title': dict(REPORTS)[kind], 'headers': headers, 'rows': rows}])


def _plain(x):
    return format(Decimal(x).normalize(), 'f')


def _tax_year_label(y):
    return f'{y}-{(y + 1) % 100:02d}'


@company_owner_required
def tds(request):
    from .payroll_engine import TAX_RULES, _tax_rules, annual_tax, tax_year_for_period
    company = company_of(request)
    t = timezone.localdate()
    if request.method == 'POST':
        year = (request.POST.get('tax_year') or '').strip()
        try:
            if len(year) != 7 or year[4] != '-':
                raise ValueError
            slabs_text = request.POST.get('slabs') or ''
            TaxYearRule.parse_slabs(slabs_text)
            row, created = TaxYearRule.objects.update_or_create(tax_year=year, defaults={
                'standard_deduction': dec(request.POST.get('standard_deduction')), 'rebate_limit': dec(request.POST.get('rebate_limit')),
                'cess_percent': dec(request.POST.get('cess_percent'), Decimal('4')), 'slabs': slabs_text, 'note': (request.POST.get('note') or '')[:200]})
            _log(request, 'CREATE' if created else 'UPDATE', row, f'Tax year rules {year}')
            messages.success(request, f'Tax year {year} saved. Payroll uses it for months in that year.')
        except (ValueError, TypeError, InvalidOperation):
            messages.error(request, 'Check the tax year (like 2027-28), the amounts and the slabs. Nothing was saved.')
        return redirect('stat_tds')
    start_y = fy_of(t)
    year = _tax_year_label(start_y)
    used = tax_year_for_period((datetime.date(start_y, 4, 1), datetime.date(start_y + 1, 3, 31)))
    structures = {s.employee_id: s for s in SalaryStructure.objects.filter(employee__company=company)}
    lines = PayrollRunLine.objects.filter(payroll_run__company=company, payroll_run__status__in=('APPROVED', 'RELEASED')).select_related('employee', 'payroll_run')
    paid = {}
    for l in lines:
        try:
            d = datetime.datetime.strptime(l.payroll_run.month, '%B %Y').date()
        except ValueError:
            continue
        if datetime.date(start_y, 4, 1) <= d <= datetime.date(start_y + 1, 3, 31):
            x = paid.setdefault(l.employee_id, [0, D0, D0])
            x[0] += 1
            x[1] += l.gross_salary
            x[2] += l.tds
    rows = []
    for e in Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code'):
        s = structures.get(e.pk)
        if not s:
            continue
        n, gross_so_far, tds_so_far = paid.get(e.pk, [0, D0, D0])
        projected = gross_so_far + s.gross_salary * (12 - n)
        tax = annual_tax(projected, used)
        left = 12 - n
        rows.append([e.employee_code, e.full_name, e.pan_number or 'MISSING', q(projected), tax, q(tds_so_far), q(max(tax - tds_so_far, D0) / left) if left else D0])
    existing = TaxYearRule.objects.filter(tax_year__in=[year, _tax_year_label(start_y + 1)]).first()
    base = _tax_rules(used)
    default_slabs = '\n'.join(f'{"" if u is None else int(u)}:{_plain(r * 100)}' for u, r in base['slabs'])
    form = {'title': 'Add or change the rules for a tax year', 'button': 'Save tax year', 'fields': [
        {'name': 'tax_year', 'label': 'Tax year (e.g. 2027-28)', 'value': _tax_year_label(start_y + 1)}, {'name': 'standard_deduction', 'label': 'Standard deduction (Rs)', 'type': 'number', 'value': int(base['standard_deduction'])},
        {'name': 'rebate_limit', 'label': 'Rebate limit (taxable income, Rs)', 'type': 'number', 'value': int(base['rebate_limit'])}, {'name': 'cess_percent', 'label': 'Cess %', 'type': 'number', 'value': _plain(base['cess'] * 100)},
        {'name': 'slabs', 'label': 'Slabs (upper limit:rate%, last line without limit)', 'type': 'textarea', 'value': default_slabs}]}
    return _page(request, 'TDS and tax year', f'Projection for tax year {year} using the rules in force ({used}; the Income-tax Act, 2025 speaks of a "tax year", shown here as {year}). Rules for a new year are added below, with no code change.',
                 forms=[form],
                 tables=[{'title': f'Annual TDS projection, tax year {year}', 'headers': ['Code', 'Employee', 'PAN', 'Projected annual income', 'Annual tax', 'TDS so far', 'Per remaining month'], 'rows': rows,
                          'note': 'Salary income, new regime, before declared deductions. Projected = released months + current salary for the rest of the year.'},
                         {'title': 'Tax years saved here', 'headers': ['Tax year', 'Standard deduction', 'Rebate limit', 'Cess %', 'Note'],
                          'rows': [[r.tax_year, r.standard_deduction, r.rebate_limit, r.cess_percent, r.note] for r in TaxYearRule.objects.all()]}],
                 downloads=[{'label': 'Quarterly TDS statement (Form 24Q data) for the year', 'url': '/statutory/reports/?report=tds&period=year'}])


urlpatterns = [
    path('statutory/center/', center, name='stat_center'),
    path('statutory/files/', files, name='stat_files'),
    path('statutory/state-rates/', state_rates, name='stat_state_rates'),
    path('statutory/employees/', profiles, name='stat_profiles'),
    path('statutory/gratuity/', gratuity, name='stat_gratuity'),
    path('statutory/bonus/', bonus, name='stat_bonus'),
    path('statutory/minimum-wages/', minwage, name='stat_minwage'),
    path('statutory/reports/', reports, name='stat_reports'),
    path('statutory/tds/', tds, name='stat_tds'),
]
