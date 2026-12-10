"""Attendance calendar: HR marks one day as Week off / Absent, or clears the mark. Week off shows only on days HR marks."""
import datetime

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.urls import path
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .attendance_control import month_locked
from .audit import log_action
from .models import Attendance, Employee, LeaveRequest
from .permissions import company_owner_required, scope_employees

WEEKOFF_TAG = 'WEEK OFF'
ABSENT_NOTE = 'Marked absent by HR'


def _back(request, emp):
    target = request.POST.get('back') or ''
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return redirect(target)
    return redirect('attendance')


@company_owner_required
@require_POST
def mark_day(request):
    emp = scope_employees(request, Employee.objects.all()).filter(pk=request.POST.get('employee') or 0).first()
    if emp is None:
        messages.error(request, 'Choose an employee.')
        return redirect('attendance')
    try:
        day = datetime.date.fromisoformat(request.POST.get('date', ''))
    except ValueError:
        messages.error(request, 'Choose a valid date.')
        return _back(request, emp)
    kind = request.POST.get('kind')
    if kind not in ('WEEKOFF', 'ABSENT', 'CLEAR'):
        messages.error(request, 'Choose Week off, Absent or Clear.')
        return _back(request, emp)
    who = f'{emp.full_name} on {day:%d %b %Y}'
    if day < emp.date_of_joining:
        messages.error(request, f'{who}: this is before the joining date.')
        return _back(request, emp)
    if month_locked(emp.company, day):
        messages.error(request, f'{who}: the month is locked.')
        return _back(request, emp)
    rec = Attendance.objects.filter(employee=emp, date=day).first()
    if rec and rec.check_in:
        messages.error(request, f'{who}: there is a punch on this day. Edit the punch instead.')
        return _back(request, emp)
    if LeaveRequest.objects.filter(employee=emp, status='APPROVED', from_date__lte=day, to_date__gte=day).exists():
        messages.error(request, f'{who}: an approved leave covers this day.')
        return _back(request, emp)
    is_weekoff = bool(rec and rec.status == 'LEAVE' and (rec.remarks or '').upper().startswith(WEEKOFF_TAG))
    with transaction.atomic():
        if kind == 'WEEKOFF':
            Attendance.objects.update_or_create(employee=emp, date=day, defaults={
                'status': 'LEAVE', 'check_in': None, 'check_out': None, 'remarks': WEEKOFF_TAG})
            done = 'marked Week off'
        elif kind == 'ABSENT':
            Attendance.objects.update_or_create(employee=emp, date=day, defaults={
                'status': 'ABSENT', 'check_in': None, 'check_out': None, 'remarks': ABSENT_NOTE})
            done = 'marked Absent'
        else:
            if rec and (is_weekoff or rec.status == 'ABSENT'):
                rec.delete()
                done = 'cleared'
            else:
                messages.info(request, f'{who}: nothing to clear.')
                return _back(request, emp)
        log_action(request, 'UPDATE', emp, company=emp.company, details=f'Calendar: {emp.employee_code} {day:%d %b %Y} {done}')
    messages.success(request, f'{who}: {done}.')
    return _back(request, emp)


urlpatterns = [path('attendance/mark-day/', mark_day, name='attendance_mark_day')]
