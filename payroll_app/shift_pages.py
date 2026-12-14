"""Assign Shifts (give one shift to many employees at once) and Daily Working Hours (one day, everyone: in, out, hours, late, overtime).
Both build on the existing shift and attendance records; nothing in payroll changes."""
import csv
import datetime

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from .attendance_hours import label as hours_label
from .audit import log_action
from .models import Attendance, Employee
from .models_phase4 import Shift, ShiftAssignment
from .permissions import company_owner_required
from .phase4 import _assign_shift, day_summary, shift_for


def _date(text, default):
    try:
        return datetime.date.fromisoformat((text or '').strip())
    except ValueError:
        return default


def _safe(v):
    v = '' if v is None else str(v)
    return "'" + v if v[:1] in ('=', '+', '-', '@') else v


def _mins(m):
    return '' if m is None else f'{m // 60}h {m % 60:02d}m'


@company_owner_required
def shift_assign(request):
    company = request.user.company
    today = timezone.localdate()
    employees = list(Employee.objects.filter(company=company).order_by('first_name', 'last_name'))
    shifts = list(Shift.objects.filter(company=company, active=True))
    if request.method == 'POST':
        shift = next((s for s in shifts if str(s.pk) == request.POST.get('shift', '')), None)
        start = _date(request.POST.get('effective_from'), None)
        end = _date(request.POST.get('effective_to'), None) if request.POST.get('effective_to') else None
        picked = set(request.POST.getlist('employee'))
        import decimal as _dec
        _meth = request.POST.get('allowance_method') or 'PER_DAY'
        _amt_raw = (request.POST.get('allowance_amount') or '').strip()
        _amt, _aerr = None, None
        if _meth not in ('PER_DAY', 'MONTHLY'):
            _aerr = 'Choose a valid allowance type.'
        elif _amt_raw:
            try:
                _amt = _dec.Decimal(_amt_raw)
                if not (0 <= _amt <= _dec.Decimal('99999.99')) or _amt != _amt.quantize(_dec.Decimal('0.01')):
                    raise ValueError
            except (ArithmeticError, ValueError):
                _amt, _aerr = None, 'Allowance amount must be a number from 0 to 99999.99 (2 decimals at most).'
        chosen = [e for e in employees if str(e.pk) in picked]          # only this company's people
        problem = None
        if shift is None:
            problem = 'Choose a shift. Create one first on the Shifts page if the list is empty.'
        elif start is None:
            problem = 'Choose the date the shift starts.'
        elif end is not None and end < start:
            problem = 'Effective to cannot be before Effective from.'
        elif not chosen:
            problem = 'Tick at least one employee.'
        if problem is None and _aerr:
            problem = _aerr
        if problem:
            messages.error(request, problem)
        else:
            for e in chosen:
                _assign_shift(company, e, shift, start, end, allowance_amount=_amt, allowance_method=_meth)
            period = f'from {start:%d %b %Y}' + (f' to {end:%d %b %Y}' if end else ' onwards')
            log_action(request, 'UPDATE', chosen[0], details=f'Shift {shift.name} set for {len(chosen)} employee(s) {period}')
            # shift-notify: tell each assigned employee (only those who have a login)
            try:
                from .models import Notification
                _when = f'{shift.start_time:%H:%M}-{shift.end_time:%H:%M}'
                _note = f'You are assigned to the {shift.name} shift ({_when}) {period}.'[:255]
                Notification.objects.bulk_create([Notification(recipient_id=e.user_id, message=_note, link='/') for e in chosen if e.user_id])
                # shift-email: also email every assigned employee who has an email address
                _mails = [(f'Shift assigned: {shift.name}', _note + ' - Namma Payroll', None, [e.email]) for e in chosen if e.email][:300]
                if _mails:
                    _send_async(_mails)
            except Exception:
                pass
            messages.success(request, f'{len(chosen)} employee(s) assigned to {shift.name} {period}.')
            return redirect('shift_assign')
    rows = [{'e': e, 'shift': shift_for(e, today)} for e in employees]
    departments = sorted({e.department for e in employees if e.department})
    return render(request, 'shift_pages/shift_assign.html', {'rows': rows, 'shifts': shifts, 'today': today.isoformat(), 'departments': departments})


@company_owner_required
def hr_day_hours(request):
    company = request.user.company
    today = timezone.localdate()
    day = _date(request.GET.get('date'), today)
    records = {a.employee_id: a for a in Attendance.objects.filter(employee__company=company, date=day)}
    rows = []
    for e in Employee.objects.filter(company=company).order_by('first_name', 'last_name'):
        rec = records.get(e.pk)
        sh = shift_for(e, day)
        info = day_summary(rec, sh) if rec else {'worked': None, 'late': None, 'overtime': None}
        rows.append({'e': e, 'rec': rec, 'shift': sh, 'hours': hours_label(day, rec.check_in, rec.check_out) if rec else '\u2014',
                     'late': info['late'], 'overtime': _mins(info['overtime']) if info['overtime'] else ''})
    if request.GET.get('export') == 'csv':
        resp = HttpResponse(content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="daily-working-hours-{day.isoformat()}.csv"'
        w = csv.writer(resp)
        w.writerow(['Date', 'Employee code', 'Employee', 'Shift', 'Status', 'Check in', 'Check out', 'Hours worked', 'Late', 'Overtime'])
        for r in rows:
            rec = r['rec']
            w.writerow([day.isoformat(), _safe(r['e'].employee_code), _safe(f"{r['e'].first_name} {r['e'].last_name}".strip()), _safe(r['shift'] or ''),
                        rec.get_status_display() if rec else 'No record', rec.check_in.strftime('%H:%M') if rec and rec.check_in else '',
                        rec.check_out.strftime('%H:%M') if rec and rec.check_out else '', r['hours'], 'Yes' if r['late'] else '', r['overtime']])
        return resp
    counts = {'present': sum(1 for r in rows if r['rec'] and r['rec'].status in ('PRESENT', 'HALF_DAY')),
              'no_record': sum(1 for r in rows if not r['rec']), 'late': sum(1 for r in rows if r['late'])}
    return render(request, 'shift_pages/day_hours.html', {'rows': rows, 'day': day.isoformat(), 'counts': counts,
                  'prev': (day - datetime.timedelta(days=1)).isoformat(), 'next': (day + datetime.timedelta(days=1)).isoformat()})


urlpatterns = [
    path('hr/shifts/assign/', shift_assign, name='shift_assign'),
    path('hr/day-hours/', hr_day_hours, name='hr_day_hours'),
]


def _send_async(mails):
    """Send the shift e-mails in the background so the page does not wait for the mail server."""
    import threading
    from django.core.mail import send_mass_mail
    from django.conf import settings as _st
    data = tuple((s, b, f or _st.DEFAULT_FROM_EMAIL, r) for s, b, f, r in mails)
    threading.Thread(target=lambda: send_mass_mail(data, fail_silently=True), daemon=True).start()
