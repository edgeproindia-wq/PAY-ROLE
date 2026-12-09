"""Overtime allowance: worked out from attendance and shift timings, paid in payroll only after HR approves it."""
import datetime
from decimal import Decimal, ROUND_HALF_UP

from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone

from .attendance_control import Rules, employee_month
from .audit import log_action
from .models import Attendance, Employee
from .models_overtime import OvertimeClaim
from .permissions import company_owner_required

D0 = Decimal('0')


def q2(v):
    return Decimal(v).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def hourly_rate(gross, days_in_month, rules):
    """Pay for one overtime hour = gross / days in month / hours that make a day x overtime multiplier (all set by the company)."""
    if not days_in_month or not Decimal(rules.policy.ot_hours_per_day):
        return D0
    return Decimal(gross) / days_in_month / Decimal(rules.policy.ot_hours_per_day) * Decimal(rules.policy.ot_multiplier)


def month_hours(employee, start, end, rules):
    recs = {a.date: a for a in Attendance.objects.filter(employee=employee, date__range=(start, end))}
    minutes = employee_month(employee, start, end, rules, recs)['ot_min']
    hours = Decimal(minutes) / 60
    cap = Decimal(rules.policy.ot_cap_hours)
    return min(hours, cap) if cap else hours


def month_bounds(first):
    nxt = (first.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return first, nxt - datetime.timedelta(days=1)


def calculate(company, first):
    """Create or refresh the claims of the month. A claim that HR has already decided is left alone."""
    from .salary_history import salary_for_period
    start, end = month_bounds(first)
    rules = Rules(company)
    done = 0
    for emp in Employee.objects.filter(company=company, employment_status='ACTIVE'):
        if emp.date_of_joining and emp.date_of_joining > end:
            continue
        hours = month_hours(emp, start, end, rules)
        existing = OvertimeClaim.objects.filter(employee=emp, month_start=start).first()
        if existing and existing.status != 'PENDING':
            continue
        if not hours:
            if existing:
                existing.delete()
            continue
        ss = salary_for_period(emp, (start, end))
        if not ss:
            continue
        raw = hourly_rate(Decimal(ss.gross_salary), (end - start).days + 1, rules)
        OvertimeClaim.objects.update_or_create(employee=emp, month_start=start, defaults={
            'company': company, 'hours': q2(hours), 'rate': q2(raw), 'amount': q2(hours * raw)})
        done += 1
    return done


def approved_overtime(employee, run, period):
    """Approved overtime of this payroll month that has not been paid in another run. Claims it for this run."""
    qs = OvertimeClaim.objects.filter(employee=employee, month_start=period[0], status='APPROVED').filter(
        Q(paid_in_run__isnull=True) | Q(paid_in_run=run))
    total = sum((c.amount for c in qs), D0)
    if total:
        qs.update(paid_in_run=run)
    return q2(total)


def release_overtime(run, employees):
    OvertimeClaim.objects.filter(paid_in_run=run, employee__in=employees).update(paid_in_run=None)


# ------------------------------------------------------------------ page
def _months():
    today = timezone.localdate()
    out, d = [], today.replace(day=1)
    for _ in range(12):
        out.append(d)
        d = (d - datetime.timedelta(days=1)).replace(day=1)
    return out


@company_owner_required
def approval(request):
    company = request.user.company
    months = _months()
    try:
        first = datetime.datetime.strptime(request.GET.get('month') or request.POST.get('month') or '', '%Y-%m').date()
    except ValueError:
        first = months[0]
    start, _end = month_bounds(first)
    if request.method == 'POST':
        act = request.POST.get('action')
        qs = OvertimeClaim.objects.filter(company=company, month_start=start)
        if act == 'calculate':
            n = calculate(company, start)
            messages.success(request, f'Overtime worked out for {n} employee(s).')
        elif act in ('approve', 'reject'):
            pk = request.POST.get('claim')
            targets = qs.filter(pk=pk) if pk else qs.filter(status='PENDING') if act == 'approve' else qs.none()
            targets = targets.exclude(paid_in_run__isnull=False)
            n = targets.update(status='APPROVED' if act == 'approve' else 'REJECTED', decided_by=request.user, decided_at=timezone.now())
            log_action(request, 'UPDATE', None, details=f'Overtime {act}d for {start:%b %Y}: {n} claim(s)', company=company)
            messages.success(request, f'{n} claim(s) {act}d.')
        return redirect(f"{reverse('ot_approval')}?month={start:%Y-%m}")
    claims = list(OvertimeClaim.objects.filter(company=company, month_start=start).select_related('employee'))
    pol = Rules(company).policy
    alerts = []
    if not pol.ot_enabled:
        alerts.append(('Medium', 'Overtime', 'Overtime pay is switched off in Attendance rules, so nothing here will be paid.'))
    if not pol.ot_approval_required:
        alerts.append(('Medium', 'Overtime', 'Approval is switched off in Attendance rules: overtime goes straight into payroll and these claims are not used.'))
    rows = []
    for c in claims:
        act = ''
        if c.paid_in_run_id:
            act = f'In payroll ({c.paid_in_run.month})'
        else:
            act = {'post': {'action': 'approve', 'claim': c.pk, 'month': f'{start:%Y-%m}'}, 'label': 'Approve'} if c.status != 'APPROVED' else ''
        rows.append([c.employee.employee_code, c.employee.full_name, c.hours, c.rate, c.amount, c.get_status_display(),
                     act, {'post': {'action': 'reject', 'claim': c.pk, 'month': f'{start:%Y-%m}'}, 'label': 'Reject'} if not c.paid_in_run_id and c.status != 'REJECTED' else ''])
    mk = f'{start:%Y-%m}'
    forms = [{'title': 'Month', 'method': 'get', 'button': 'Show', 'fields': [{'label': 'Month', 'name': 'month', 'value': mk, 'options': [(f'{m:%Y-%m}', f'{m:%B %Y}') for m in months]}]},
             {'title': 'Step 1. Work out overtime from attendance and shifts', 'hidden': {'action': 'calculate', 'month': mk}, 'button': 'Work out overtime', 'fields': []},
             {'title': 'Step 2. Approve (or use Approve / Reject on each row)', 'hidden': {'action': 'approve', 'month': mk}, 'button': 'Approve all waiting', 'fields': []}]
    return render(request, 'statutory2/page.html', {
        'title': 'Overtime approval', 'subtitle': 'Overtime comes from attendance and shift timings. Work it out, approve it, and payroll adds the approved amount as "Overtime allowance".',
        'nav': [('Attendance rules', reverse('ac_policy')), ('Assign shifts', reverse('shift_assign'))], 'forms': forms, 'alerts': alerts, 'downloads': [],
        'tables': [{'title': f'{start:%B %Y}', 'headers': ['Code', 'Employee', 'Hours', 'Rate / hour', 'Amount', 'Status', '', ''], 'rows': rows}],
    })


urlpatterns = [path('hr/overtime/', approval, name='ot_approval')]
