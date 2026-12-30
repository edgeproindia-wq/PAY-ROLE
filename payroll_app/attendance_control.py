"""Attendance & leave control pages (owner) and the employee request page.

Adds, without changing the existing attendance / leave screens: day status (weekly off, holiday, late, early, missing punch,
work from home), overtime and shift allowance (paid through payroll only when HR switches them on), regularisation requests,
monthly lock, leave policy with accrual and carry forward, and leave encashment."""
import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from .attendance_models import (AttendanceLock, AttendancePolicy, AttendanceRequest, LeaveEncashment, LeavePolicy,
                                ShiftAllowance)
from .audit import log_action
from .models import Attendance, Employee, LeaveRequest
from .models_phase4 import Shift
from .pay_cycle_calc import CalendarRules, calendar_for, pattern_for, pattern_key
from .permissions import company_owner_required, role_required
from .phase4 import shift_for

D = Decimal
WFH_TAG = 'WFH'
LEAVE_LABELS = dict(LeaveRequest.LEAVE_TYPE_CHOICES)


def q2(v):
    return D(v).quantize(D('0.01'), rounding=ROUND_HALF_UP)


def q1(v):
    return D(v).quantize(D('0.1'), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ lock
def month_locked(company, day):
    return AttendanceLock.objects.filter(company=company, year=day.year, month=day.month).exists()


# ------------------------------------------------------------------ day facts
def policy_for(company):
    return AttendancePolicy.objects.get_or_create(company=company)[0]


def _mins(t):
    return t.hour * 60 + t.minute


def _tm(v):
    return v if isinstance(v, datetime.time) else datetime.time.fromisoformat(str(v))


class Rules:
    """Calendar rules + shift per employee, cached for one page / one payroll calculation."""

    def __init__(self, company):
        self.company = company
        self.policy = policy_for(company)
        self._cal = {}

    def kind(self, emp, day):
        cal = calendar_for(emp, None)
        key = (cal.pk if cal else None, pattern_key(emp))
        if key not in self._cal:
            self._cal[key] = pattern_for(emp, CalendarRules.load(cal))
        return self._cal[key].kind(day)

    def times(self, emp, day):
        """start, end, break, scheduled minutes, late grace, early grace for this employee on this day."""
        sh, p = shift_for(emp, day), self.policy
        if sh:
            start, end, brk, late = _mins(sh.start_time), _mins(sh.end_time), sh.break_minutes, sh.grace_minutes
        else:
            start, end, brk, late = _mins(_tm(p.standard_start)), _mins(_tm(p.standard_end)), p.break_minutes, p.late_grace_minutes
        overnight = end <= start
        sched = max((end + 1440 if overnight else end) - start - brk, 0)
        return {'start': start, 'end': end, 'break': brk, 'sched': sched, 'late': late,
                'early': p.early_grace_minutes, 'overnight': overnight, 'shift': sh}


def day_facts(emp, rec, day, rules, today=None):
    today = today or timezone.localdate()
    kind = rules.kind(emp, day)
    f = {'kind': kind, 'late': False, 'early': False, 'late_min': 0, 'early_min': 0, 'missing': False, 'ot': 0, 'wfh': False, 'worked': None}
    if rec is None:
        f['label'] = {'HOLIDAY': 'Holiday', 'WEEKLY_OFF': 'Weekly off'}.get(kind, 'Absent' if day < today else '')
        return f
    f['label'] = rec.get_status_display()
    f['wfh'] = (rec.remarks or '').upper().startswith(WFH_TAG)
    if rec.status not in ('PRESENT', 'HALF_DAY'):
        return f
    t = rules.times(emp, day)
    if rec.check_in and rec.check_out:
        a, b = _mins(rec.check_in), _mins(rec.check_out)
        if b < a:
            b += 1440
        f['worked'] = max(b - a - t['break'], 0)
        f['ot'] = max(f['worked'] - t['sched'], 0)
    if rec.check_in and _mins(rec.check_in) > t['start'] + t['late']:
        f['late'] = True
        f['late_min'] = _mins(rec.check_in) - t['start']
    if rec.check_out and not t['overnight'] and _mins(rec.check_out) < t['end'] - t['early']:
        f['early'] = True
        f['early_min'] = t['end'] - _mins(rec.check_out)
    if day < today and bool(rec.check_in) != bool(rec.check_out):
        f['missing'] = True
    return f


def month_bounds(year, month):
    start = datetime.date(year, month, 1)
    return start, (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)


def _month_arg(request):
    raw = request.POST.get('month') or request.GET.get('month') or ''
    try:
        y, m = raw.split('-')
        y, m = int(y), int(m)
        datetime.date(y, m, 1)
    except (ValueError, TypeError):
        t = timezone.localdate()
        y, m = t.year, t.month
    return y, m


def assignment_on(emp, day):
    from django.db.models import Q
    from .models_phase4 import ShiftAssignment
    return (ShiftAssignment.objects.filter(employee=emp, effective_from__lte=day)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day)).select_related('shift').first())


def _allowance_terms(a):
    """(amount, method) for one shift assignment: its own amount, else the shift's default per-day allowance."""
    if a is None:
        return D(0), 'PER_DAY'
    if a.allowance_amount is not None:
        return D(a.allowance_amount), a.allowance_method or 'PER_DAY'
    al = getattr(a.shift, 'allowance', None)
    return (D(al.amount_per_day), 'PER_DAY') if al else (D(0), 'PER_DAY')


def shift_allowance_for(employee, period):
    """Shift allowance for the payroll month (the part of 'other earnings' that comes from shifts)."""
    if not period:
        return D(0)
    from .models_phase4 import ShiftAssignment
    if not (ShiftAllowance.objects.filter(company=employee.company, amount_per_day__gt=0).exists()
            or ShiftAssignment.objects.filter(employee=employee, allowance_amount__gt=0).exists()):
        return D(0)
    recs = {a.date: a for a in Attendance.objects.filter(employee=employee, date__range=period)}
    return employee_month(employee, period[0], period[1], Rules(employee.company), recs)['allow_amount']


def employee_month(emp, start, end, rules, recs):
    """Counts for one employee for the month. recs: {date: Attendance}."""
    s = {'present': D(0), 'absent': 0, 'leave': 0, 'weekly_off': 0, 'holiday': 0, 'late': 0, 'early': 0, 'late_min': 0, 'early_min': 0,
         'missing': 0, 'wfh': 0, 'ot_min': 0, 'allow_days': D(0), 'allow_amount': D(0)}
    monthly = {}
    d = max(start, emp.date_of_joining)
    while d <= end:
        rec = recs.get(d)
        f = day_facts(emp, rec, d, rules)
        if rec:
            if rec.status == 'PRESENT':
                s['present'] += 1
            elif rec.status == 'HALF_DAY':
                s['present'] += D('0.5')
            elif rec.status == 'ABSENT':
                s['absent'] += 1
            elif rec.status == 'LEAVE':
                s['leave'] += 1
        elif f['kind'] == 'WEEKLY_OFF':
            s['weekly_off'] += 1
        elif f['kind'] == 'HOLIDAY':
            s['holiday'] += 1
        s['late'] += f['late']
        s['early'] += f['early']
        s['late_min'] += f['late_min']
        s['early_min'] += f['early_min']
        s['missing'] += f['missing']
        s['wfh'] += f['wfh']
        s['ot_min'] += f['ot'] if f['ot'] >= rules.policy.ot_min_minutes else 0
        if rec and rec.status in ('PRESENT', 'HALF_DAY'):
            a = assignment_on(emp, d)
            amt, method = _allowance_terms(a)
            if amt:
                u = D(1) if rec.status == 'PRESENT' else D('0.5')
                s['allow_days'] += u
                if method == 'MONTHLY':
                    monthly[a.pk] = amt
                else:
                    s['allow_amount'] += amt * u
        d += datetime.timedelta(days=1)
    s['allow_amount'] += sum(monthly.values(), D(0))
    return s


# ------------------------------------------------------------------ payroll hook
def attendance_earnings(employee, run, period, gross, days_in_month):
    """Overtime + shift allowance + approved leave encashment for this payroll month. Returns (amount, taxable_amount).
    Everything is 0 unless HR switched overtime on, set a shift allowance, or approved an encashment."""
    total = D(0)
    taxable = D(0)
    enc = LeaveEncashment.objects.filter(employee=employee, status='APPROVED', paid_in_run__isnull=True)
    enc_total = sum((e.amount for e in enc), D(0))
    if enc_total:
        enc.update(paid_in_run=run, status='PAID')
        total += enc_total
    if period:
        rules = Rules(employee.company)
        from .models_phase4 import ShiftAssignment as _SA
        has_allow = (ShiftAllowance.objects.filter(company=employee.company, amount_per_day__gt=0).exists()
                     or _SA.objects.filter(employee=employee, allowance_amount__gt=0).exists())
        if rules.policy.ot_enabled or has_allow:
            recs = {a.date: a for a in Attendance.objects.filter(employee=employee, date__range=period)}
            s = employee_month(employee, period[0], period[1], rules, recs)
            ot_paid = D(0)
            if rules.policy.ot_enabled and rules.policy.ot_approval_required:
                from .overtime_module import approved_overtime      # only overtime that HR has approved
                ot_paid = approved_overtime(employee, run, period)
            elif rules.policy.ot_enabled and s['ot_min'] and days_in_month:
                hours = D(s['ot_min']) / 60
                cap = D(rules.policy.ot_cap_hours)
                if cap:
                    hours = min(hours, cap)
                rate = D(gross) / days_in_month / D(rules.policy.ot_hours_per_day) * D(rules.policy.ot_multiplier)
                ot_paid = hours * rate
            total += ot_paid + s['allow_amount']
            taxable = ot_paid + s['allow_amount']                  # overtime and shift allowance are taxable pay
    return q2(total), q2(taxable)


# ------------------------------------------------------------------ leave policy balance
def apply_policy(employee, year, result):
    """Re-work the leave balance for leave types that have a company policy. Types without a policy keep the old numbers."""
    pols = {p.leave_type: p for p in LeavePolicy.objects.filter(company=employee.company)}
    if not pols:
        return result
    today = timezone.localdate()
    out = dict(result)
    for lt, p in pols.items():
        def taken(y):
            return D(sum(lv.days for lv in LeaveRequest.objects.filter(employee=employee, leave_type=lt, status='APPROVED', from_date__year=y)))

        def enc(y):
            return sum((e.days for e in LeaveEncashment.objects.filter(employee=employee, leave_type=lt, year=y, status__in=['APPROVED', 'PAID'])), D(0))
        months = 12 if p.accrual == 'YEARLY' or year < today.year else (today.month if year == today.year else 0)
        accrued = q1(D(p.annual_days) * months / 12) if p.accrual == 'MONTHLY' else D(p.annual_days)
        carried = D(0)
        if p.carry_forward_max:
            carried = min(max(D(p.annual_days) - taken(year - 1) - enc(year - 1), D(0)), D(p.carry_forward_max))
        entitled = accrued + carried
        t, e = taken(year), enc(year)
        out[lt] = {'label': LEAVE_LABELS.get(lt, lt), 'entitled': entitled, 'taken': t,
                   'remaining': max(entitled - t - e, D(0)), 'encashed': e, 'carried': carried}
    return out


def daily_basic(emp, day):
    from .salary_history import salary_for_period
    ss = salary_for_period(emp, (day.replace(day=1), day))
    return q2(D(ss.basic) / 30) if ss else D(0)


# ------------------------------------------------------------------ requests
def apply_request(req, user):
    """Approve: write the attendance record. Returns an error text or ''."""
    if month_locked(req.company, req.date):
        return f'{req.date:%B %Y} is locked. Unlock the month first.'
    rec, _ = Attendance.objects.get_or_create(employee=req.employee, date=req.date, defaults={'status': 'PRESENT'})
    note = f'{"WFH" if req.kind == "WFH" else "Regularised"}: {req.reason}'[:255]
    rec.status = 'PRESENT'
    rec.remarks = note
    if req.check_in:
        rec.check_in = req.check_in
    if req.check_out:
        rec.check_out = req.check_out
    rec.save()
    return ''


def _decide(request, req, action):
    comment = (request.POST.get('comment') or '')[:255]
    if req.status != 'PENDING':
        messages.error(request, 'This request was already decided.')
        return
    if action == 'approve':
        err = apply_request(req, request.user)
        if err:
            messages.error(request, err)
            return
        req.status = 'APPROVED'
    else:
        req.status = 'REJECTED'
    req.decided_by, req.decided_at, req.comment = request.user, timezone.now(), comment
    req.save()
    log_action(request, 'UPDATE', req, details=f'{req.get_kind_display()} {req.status.lower()} for {req.employee} on {req.date}', company=req.company)
    messages.success(request, f'Request {req.status.lower()}.')


# ------------------------------------------------------------------ owner pages
TABS = [('ac_calendar', 'Calendar'), ('ac_daily', 'Daily Status'), ('ac_monthly', 'Monthly Summary & Overtime'), ('ac_requests', 'Requests'),
        ('ac_lock', 'Monthly Lock'), ('ac_policy', 'Rules & Shift Allowance'), ('ac_leave_policy', 'Leave Policy'),
        ('ac_encash', 'Leave Encashment')]


def _page(request, tab, title, **ctx):
    base = {'tabs': TABS, 'tab': tab, 'title': title, 'company': request.user.company}
    base.update(ctx)
    return render(request, 'attendance_control/ac_page.html', base)


def _emps(request):
    return Employee.objects.filter(company=request.user.company, employment_status='ACTIVE').order_by('employee_code')


@company_owner_required
def ac_daily(request):
    try:
        day = datetime.date.fromisoformat(request.GET.get('date') or '')
    except ValueError:
        day = timezone.localdate()
    co, rules = request.user.company, Rules(request.user.company)
    emps = [e for e in _emps(request) if e.date_of_joining <= day][:500]
    recs = {a.employee_id: a for a in Attendance.objects.filter(employee__in=emps, date=day)}
    rows = []
    for e in emps:
        f = day_facts(e, recs.get(e.pk), day, rules)
        rec = recs.get(e.pk)
        rows.append({'e': e, 'rec': rec, 'f': f, 'shift': shift_for(e, day), 'ot_h': round(f['ot'] / 60, 2) if f['ot'] >= rules.policy.ot_min_minutes else 0})
    flags = {k: sum(1 for r in rows if r['f'][k]) for k in ('late', 'early', 'missing', 'wfh')}
    return _page(request, 'ac_daily', 'Daily Attendance Status', day=day, rows=rows, flags=flags, locked=month_locked(co, day))


@company_owner_required
def ac_monthly(request):
    y, m = _month_arg(request)
    start, end = month_bounds(y, m)
    co, rules = request.user.company, Rules(request.user.company)
    emps = [e for e in _emps(request) if e.date_of_joining <= end]
    recs = {}
    for a in Attendance.objects.filter(employee__in=emps, date__range=(start, end)):
        recs.setdefault(a.employee_id, {})[a.date] = a
    rows, rate_note = [], rules.policy.ot_enabled
    for e in emps:
        s = employee_month(e, start, end, rules, recs.get(e.pk, {}))
        s['ot_h'] = round(s['ot_min'] / 60, 2)
        rows.append({'e': e, 's': s})
    return _page(request, 'ac_monthly', 'Monthly Attendance Summary', month=f'{y}-{m:02d}', rows=rows,
                 locked=month_locked(co, start), ot_on=rate_note)


@company_owner_required
def ac_lock(request):
    co = request.user.company
    if request.method == 'POST':
        y, m = _month_arg(request)
        if request.POST.get('action') == 'lock':
            AttendanceLock.objects.get_or_create(company=co, year=y, month=m, defaults={'locked_by': request.user})
            log_action(request, 'UPDATE', co, details=f'Attendance locked for {y}-{m:02d}', company=co)
            messages.success(request, f'{datetime.date(y, m, 1):%B %Y} is locked. No one can change attendance for it.')
        elif request.POST.get('action') == 'unlock':
            AttendanceLock.objects.filter(company=co, year=y, month=m).delete()
            log_action(request, 'UPDATE', co, details=f'Attendance unlocked for {y}-{m:02d}', company=co)
            messages.success(request, f'{datetime.date(y, m, 1):%B %Y} is unlocked.')
        return redirect('ac_lock')
    today = timezone.localdate()
    locked = {(l.year, l.month): l for l in AttendanceLock.objects.filter(company=co)}
    months, y, m = [], today.year, today.month
    for _ in range(14):
        months.append({'key': f'{y}-{m:02d}', 'label': f'{datetime.date(y, m, 1):%B %Y}', 'lock': locked.get((y, m))})
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return _page(request, 'ac_lock', 'Monthly Attendance Lock', months=months)


@company_owner_required
def ac_requests(request):
    co = request.user.company
    if request.method == 'POST':
        req = AttendanceRequest.objects.filter(pk=request.POST.get('pk') or 0, company=co).select_related('employee').first()
        if req and request.POST.get('action') in ('approve', 'reject'):
            _decide(request, req, request.POST['action'])
        return redirect('ac_requests')
    status = request.GET.get('status', 'PENDING')
    qs = AttendanceRequest.objects.filter(company=co).select_related('employee')
    if status in dict(AttendanceRequest.STATUS_CHOICES):
        qs = qs.filter(status=status)
    return _page(request, 'ac_requests', 'Attendance Requests', reqs=qs[:300], status=status,
                 statuses=AttendanceRequest.STATUS_CHOICES)


@company_owner_required
def ac_policy(request):
    co = request.user.company
    pol = policy_for(co)
    if request.method == 'POST':
        try:
            if request.POST.get('action') == 'allowance':
                for sh in Shift.objects.filter(company=co):
                    raw = request.POST.get(f'allow_{sh.pk}', '').strip()
                    amt = q2(raw or '0')
                    if amt < 0:
                        raise ValueError
                    ShiftAllowance.objects.update_or_create(shift=sh, defaults={'company': co, 'amount_per_day': amt})
                messages.success(request, 'Shift allowances saved.')
            else:
                pol.standard_start = _tm(request.POST['standard_start'])
                pol.standard_end = _tm(request.POST['standard_end'])
                pol.break_minutes = int(request.POST.get('break_minutes') or 0)
                pol.late_grace_minutes = int(request.POST.get('late_grace_minutes') or 0)
                pol.early_grace_minutes = int(request.POST.get('early_grace_minutes') or 0)
                pol.ot_enabled = request.POST.get('ot_enabled') == 'on'
                pol.ot_min_minutes = int(request.POST.get('ot_min_minutes') or 0)
                pol.ot_multiplier = D(request.POST.get('ot_multiplier') or '1')
                pol.ot_hours_per_day = D(request.POST.get('ot_hours_per_day') or '8')
                pol.ot_cap_hours = int(request.POST.get('ot_cap_hours') or 0)
                pol.ot_approval_required = request.POST.get('ot_approval_required') == 'on'
                if pol.ot_hours_per_day <= 0 or pol.ot_multiplier < 0:
                    raise ValueError
                pol.save()
                log_action(request, 'UPDATE', pol, details='Attendance rules updated', company=co)
                messages.success(request, 'Attendance rules saved.')
        except (ValueError, KeyError, ArithmeticError):
            messages.error(request, 'Please enter valid numbers and times.')
        return redirect('ac_policy')
    shifts = [(s, getattr(s, 'allowance', None)) for s in Shift.objects.filter(company=co)]
    return _page(request, 'ac_policy', 'Attendance Rules & Shift Allowance', pol=pol, shifts=shifts)


@company_owner_required
def ac_leave_policy(request):
    co = request.user.company
    if request.method == 'POST':
        lt = request.POST.get('leave_type')
        if lt not in LEAVE_LABELS:
            messages.error(request, 'Pick a leave type.')
            return redirect('ac_leave_policy')
        if request.POST.get('action') == 'delete':
            LeavePolicy.objects.filter(company=co, leave_type=lt).delete()
            messages.success(request, 'Policy removed. This leave type uses the default yearly days again.')
            return redirect('ac_leave_policy')
        try:
            vals = {'annual_days': q1(request.POST.get('annual_days') or '0'),
                    'accrual': request.POST.get('accrual') if request.POST.get('accrual') in ('YEARLY', 'MONTHLY') else 'YEARLY',
                    'carry_forward_max': q1(request.POST.get('carry_forward_max') or '0'),
                    'encashable': request.POST.get('encashable') == 'on',
                    'max_encash_days': q1(request.POST.get('max_encash_days') or '0')}
            if min(vals['annual_days'], vals['carry_forward_max'], vals['max_encash_days']) < 0:
                raise ValueError
        except (ValueError, ArithmeticError):
            messages.error(request, 'Enter valid day counts.')
            return redirect('ac_leave_policy')
        LeavePolicy.objects.update_or_create(company=co, leave_type=lt, defaults=vals)
        log_action(request, 'UPDATE', co, details=f'Leave policy saved: {LEAVE_LABELS[lt]}', company=co)
        messages.success(request, f'{LEAVE_LABELS[lt]} policy saved.')
        return redirect('ac_leave_policy')
    pols = {p.leave_type: p for p in LeavePolicy.objects.filter(company=co)}
    rows = [(k, v, pols.get(k)) for k, v in LeaveRequest.LEAVE_TYPE_CHOICES]
    return _page(request, 'ac_leave_policy', 'Leave Policy, Accrual & Carry Forward', rows=rows)


def create_encashment(company, emp, lt, days, by=None):
    """Validate and create a PENDING encashment. Returns (obj, error)."""
    from .leave import leave_balance
    pol = LeavePolicy.objects.filter(company=company, leave_type=lt).first()
    if not pol or not pol.encashable:
        return None, f'{LEAVE_LABELS.get(lt, lt)} cannot be encashed. Turn on encashment in the Leave Policy first.'
    if days <= 0:
        return None, 'Days must be more than zero.'
    year = timezone.localdate().year
    used = sum((e.days for e in LeaveEncashment.objects.filter(employee=emp, leave_type=lt, year=year, status__in=['PENDING', 'APPROVED', 'PAID'])), D(0))
    if pol.max_encash_days and used + days > pol.max_encash_days:
        return None, f'At most {pol.max_encash_days} days a year can be encashed ({used} already requested).'
    rem = leave_balance(emp, year).get(lt, {}).get('remaining', 0)
    if days + sum((e.days for e in LeaveEncashment.objects.filter(employee=emp, leave_type=lt, year=year, status='PENDING')), D(0)) > D(rem) + 0:
        return None, f'Only {rem} days of balance are left.'
    obj = LeaveEncashment.objects.create(company=company, employee=emp, leave_type=lt, days=days, year=year,
                                         amount=q2(daily_basic(emp, timezone.localdate()) * days))
    return obj, ''


@company_owner_required
def ac_encash(request):
    co = request.user.company
    if request.method == 'POST':
        act = request.POST.get('action')
        if act == 'create':
            emp = _emps(request).filter(pk=request.POST.get('employee') or 0).first()
            try:
                days = q1(request.POST.get('days') or '0')
            except ArithmeticError:
                days = D(0)
            if emp is None:
                messages.error(request, 'Pick an employee.')
            else:
                obj, err = create_encashment(co, emp, request.POST.get('leave_type', ''), days)
                if err:
                    messages.error(request, err)
                else:
                    log_action(request, 'CREATE', obj, details=f'Encashment requested: {emp} {days} days', company=co)
                    messages.success(request, 'Encashment request added.')
        else:
            enc = LeaveEncashment.objects.filter(pk=request.POST.get('pk') or 0, company=co).first()
            if enc and enc.status == 'PENDING' and act in ('approve', 'reject'):
                enc.status = 'APPROVED' if act == 'approve' else 'REJECTED'
                enc.decided_by, enc.decided_at = request.user, timezone.now()
                enc.save()
                log_action(request, 'UPDATE', enc, details=f'Encashment {enc.status.lower()}: {enc.employee}', company=co)
                messages.success(request, 'Approved. It will be paid in the next payroll run.' if act == 'approve' else 'Rejected.')
        return redirect('ac_encash')
    enc_types = [(p.leave_type, LEAVE_LABELS.get(p.leave_type, p.leave_type)) for p in LeavePolicy.objects.filter(company=co, encashable=True)]
    return _page(request, 'ac_encash', 'Leave Encashment', items=LeaveEncashment.objects.filter(company=co).select_related('employee')[:300],
                 employees=_emps(request), enc_types=enc_types)


# ------------------------------------------------------------------ calendar view
LEAVE_SHORT = {'CASUAL': 'CL', 'SICK': 'SL', 'EARNED': 'EL', 'UNPAID': 'LOP', 'MATERNITY': 'ML', 'PATERNITY': 'PL', 'COMP_OFF': 'CO'}


def _fmt_t(t):
    return t.strftime('%I:%M %p') if t else ''


def build_calendar(emp, year, month):
    """Everything the calendar page shows for one employee and month."""
    start, end = month_bounds(year, month)
    today = timezone.localdate()
    rules = Rules(emp.company)
    recs = {a.date: a for a in Attendance.objects.filter(employee=emp, date__range=(start, end))}
    leaves = list(LeaveRequest.objects.filter(employee=emp, status='APPROVED', from_date__lte=end, to_date__gte=start))
    cal = calendar_for(emp, None)
    names = {d.date: d.name for d in cal.days.all()} if cal else {}
    first = start - datetime.timedelta(days=(start.weekday() + 1) % 7)       # weeks start on Sunday
    cells, n_present, n_absent, n_leave = [], D(0), D(0), D(0)
    offset, ndays = (start.weekday() + 1) % 7, (end - start).days + 1
    for i in range(((offset + ndays + 6) // 7) * 7):
        d = first + datetime.timedelta(days=i)
        c = {'date': d, 'day': d.day, 'in_month': d.month == month and d.year == year, 'status': '', 'css': '', 'in': '', 'out': '',
             'hours': '', 'ot': '', 'late': False, 'early': False, 'missing': False, 'wfh': False, 'remarks': '', 'shift': '', 'auto_off': False}
        if c['in_month'] and d >= emp.date_of_joining:
            rec = recs.get(d)
            f = day_facts(emp, rec, d, rules, today)
            lv = next((x for x in leaves if x.from_date <= d <= x.to_date), None)
            lv_tag = LEAVE_SHORT.get(lv.leave_type, 'Leave') if lv else ''
            if rec:
                c['in'], c['out'] = _fmt_t(rec.check_in), _fmt_t(rec.check_out)
                c['hours'] = rec.hours_label if rec.check_in else ''
                c['remarks'] = rec.remarks
                st = rec.status
                if st == 'PRESENT':
                    c['status'], c['css'] = 'Present', 'present'
                    n_present += 1
                elif st == 'HALF_DAY':
                    c['status'], c['css'] = 'Half day', 'half'
                    n_present += D('0.5')
                    n_absent += D('0.5')
                elif st == 'ABSENT':
                    c['status'], c['css'] = 'Absent', 'absent'
                    n_absent += 1
                elif (rec.remarks or '').upper().startswith('WEEK OFF'):
                    c['status'], c['css'] = 'Week off', 'weekoff'          # marked by HR from the calendar
                else:
                    c['status'], c['css'] = ('Leave (%s)' % lv_tag) if lv_tag else 'Leave', 'leave'
                    n_leave += 1
            elif lv:
                c['status'], c['css'] = 'Leave (%s)' % lv_tag, 'leave'
                n_leave += 1
            elif f['kind'] == 'HOLIDAY':
                c['status'], c['css'] = names.get(d) or 'Holiday', 'holiday'
            elif f['kind'] == 'WEEKLY_OFF':
                c['auto_off'] = True        # the pattern still drives payroll, but the calendar names a Week off only when HR marks it
            elif d < today:
                c['status'], c['css'] = 'Absent', 'absent'            # a past working day with no punch and no record reads Absent (display only; payroll still uses the saved records)
                n_absent += 1
            c['late'], c['early'], c['missing'], c['wfh'] = f['late'], f['early'], f['missing'], f['wfh']
            if f['ot'] >= rules.policy.ot_min_minutes and f['ot']:
                c['ot'] = '%s Hrs. OT' % round(f['ot'] / 60, 1)
            sh = shift_for(emp, d)
            t = rules.times(emp, d)
            c['shift'] = '%02d:%02d – %02d:%02d' % (t['start'] // 60, t['start'] % 60, t['end'] // 60, t['end'] % 60)
            if sh:
                c['shift'] = '%s (%s)' % (sh.name, c['shift'])
        cells.append(c)
    total = n_present + n_absent + n_leave
    pct = lambda v: round(float(v) / float(total) * 100, 1) if total else 0
    summary = {'present': n_present, 'absent': n_absent, 'leave': n_leave,
               'p_pct': pct(n_present), 'a_pct': pct(n_absent), 'l_pct': pct(n_leave)}
    summary['stop1'] = summary['p_pct']
    summary['stop2'] = round(summary['p_pct'] + summary['a_pct'], 1)
    weeks = [cells[i:i + 7] for i in range(0, len(cells), 7)]
    prev = (start - datetime.timedelta(days=1))
    nxt = end + datetime.timedelta(days=1)
    mine = [c for c in cells if c['in_month']]
    cells_json = [{'d': c['date'].isoformat(), 'status': c['status'], 'in': c['in'], 'out': c['out'], 'hours': c['hours'], 'ot': c['ot'],
                   'late': c['late'], 'early': c['early'], 'missing': c['missing'], 'wfh': c['wfh'], 'remarks': c['remarks'],
                   'shift': c['shift']} for c in mine]
    return {'weeks': weeks, 'cells': mine, 'cells_json': cells_json, 'summary': summary, 'start': start,
            'prev': f'{prev.year}-{prev.month:02d}', 'next': f'{nxt.year}-{nxt.month:02d}',
            'locked': month_locked(emp.company, start)}


def _calendar_ctx(emp, request):
    y, m = _month_arg(request)
    return dict(build_calendar(emp, y, m), emp=emp, month=f'{y}-{m:02d}', month_label=f'{datetime.date(y, m, 1):%B %Y}')


@company_owner_required
def ac_calendar(request):
    emps = list(_emps(request))
    emp = next((e for e in emps if str(e.pk) == request.GET.get('employee')), None) or (emps[0] if emps else None)
    if emp is None:
        messages.info(request, 'There are no active employees yet.')
        return _page(request, 'ac_calendar', 'Attendance Calendar')
    ctx = _calendar_ctx(emp, request)
    return render(request, 'attendance_control/calendar.html', dict(ctx, tabs=TABS, tab='ac_calendar', title='Attendance Calendar',
                                                                    owner=True, employees=emps, company=request.user.company))


@role_required('EMPLOYEE')
def my_calendar(request):
    emp = getattr(request.user, 'employee_profile', None)
    if emp is None:
        messages.error(request, 'No employee profile is linked to this account.')
        return redirect('dashboard')
    ctx = _calendar_ctx(emp, request)
    return render(request, 'attendance_control/calendar.html', dict(ctx, title='My Attendance Calendar', owner=False, company=emp.company))


# ------------------------------------------------------------------ employee page
@role_required('EMPLOYEE')
def my_requests(request):
    emp = getattr(request.user, 'employee_profile', None)
    if emp is None:
        messages.error(request, 'No employee profile is linked to this account.')
        return redirect('dashboard')
    co = emp.company
    if request.method == 'POST':
        if request.POST.get('action') == 'encash':
            try:
                days = q1(request.POST.get('days') or '0')
            except ArithmeticError:
                days = D(0)
            obj, err = create_encashment(co, emp, request.POST.get('leave_type', ''), days)
            messages.error(request, err) if err else messages.success(request, 'Encashment request sent to HR.')
            return redirect('my_requests')
        kind = request.POST.get('kind')
        try:
            day = datetime.date.fromisoformat(request.POST.get('date') or '')
            cin = _tm(request.POST['check_in']) if request.POST.get('check_in') else None
            cout = _tm(request.POST['check_out']) if request.POST.get('check_out') else None
        except (ValueError, KeyError):
            messages.error(request, 'Enter a valid date and times.')
            return redirect('my_requests')
        reason = (request.POST.get('reason') or '').strip()[:255]
        if kind not in dict(AttendanceRequest.KIND_CHOICES) or not reason:
            messages.error(request, 'Pick a request type and give a reason.')
        elif day > timezone.localdate() and kind != 'WFH':
            messages.error(request, 'Only work from home can be requested for a future date.')
        elif day < emp.date_of_joining:
            messages.error(request, 'That date is before your joining date.')
        elif cin and cout and cout <= cin:
            messages.error(request, 'Check-out must be after check-in.')
        elif month_locked(co, day):
            messages.error(request, f'{day:%B %Y} is locked. Please contact HR.')
        elif AttendanceRequest.objects.filter(employee=emp, date=day, kind=kind, status='PENDING').exists():
            messages.error(request, 'You already have a pending request of this type for that date.')
        else:
            r = AttendanceRequest.objects.create(company=co, employee=emp, kind=kind, date=day, check_in=cin, check_out=cout, reason=reason)
            log_action(request, 'CREATE', r, details=f'{r.get_kind_display()} requested for {day}', company=co)
            messages.success(request, 'Request sent to HR for approval.')
        return redirect('my_requests')
    from .leave import leave_balance
    bal = leave_balance(emp, timezone.localdate().year)
    enc_types = [(p.leave_type, LEAVE_LABELS.get(p.leave_type, p.leave_type)) for p in LeavePolicy.objects.filter(company=co, encashable=True)]
    return render(request, 'attendance_control/my_requests.html', {
        'reqs': AttendanceRequest.objects.filter(employee=emp)[:50], 'encs': LeaveEncashment.objects.filter(employee=emp)[:20],
        'balance': bal, 'enc_types': enc_types, 'kinds': AttendanceRequest.KIND_CHOICES, 'today': timezone.localdate()})


urlpatterns = [
    path('attendance-control/calendar/', ac_calendar, name='ac_calendar'),
    path('my-calendar/', my_calendar, name='my_calendar'),
    path('attendance-control/daily/', ac_daily, name='ac_daily'),
    path('attendance-control/monthly/', ac_monthly, name='ac_monthly'),
    path('attendance-control/requests/', ac_requests, name='ac_requests'),
    path('attendance-control/lock/', ac_lock, name='ac_lock'),
    path('attendance-control/rules/', ac_policy, name='ac_policy'),
    path('attendance-control/leave-policy/', ac_leave_policy, name='ac_leave_policy'),
    path('attendance-control/encashment/', ac_encash, name='ac_encash'),
    path('my-requests/', my_requests, name='my_requests'),
]
