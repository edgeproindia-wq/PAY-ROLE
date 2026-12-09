"""Mark absent: HR/Admin marks an employee absent for one or more dates from the Leave Management page."""
import datetime

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.urls import path
from django.views.decorators.http import require_POST

from .audit import log_action
from .models import Attendance, Employee, Notification
from .permissions import company_owner_required, scope_employees

MAX_DAYS = 31


@company_owner_required
@require_POST
def mark_absent(request):
    emp = scope_employees(request, Employee.objects.all()).filter(pk=request.POST.get('employee') or 0).first()
    try:
        start = datetime.date.fromisoformat(request.POST.get('from_date', ''))
        end = datetime.date.fromisoformat(request.POST.get('to_date', '') or request.POST.get('from_date', ''))
    except ValueError:
        messages.error(request, 'Choose a valid date.')
        return redirect('leave_management')
    if emp is None:
        messages.error(request, 'Choose an employee.')
        return redirect('leave_management')
    if end < start:
        messages.error(request, 'The "to" date cannot be before the "from" date.')
        return redirect('leave_management')
    if (end - start).days + 1 > MAX_DAYS:
        messages.error(request, f'You can mark at most {MAX_DAYS} days at once.')
        return redirect('leave_management')
    reason = (request.POST.get('reason') or '').strip()[:200] or 'Marked absent by HR'
    marked, kept = [], []
    with transaction.atomic():
        day = start
        while day <= end:
            rec = Attendance.objects.filter(employee=emp, date=day).first()
            if rec and rec.status == 'LEAVE':
                kept.append(day)                                  # an approved leave stays as it is
            else:
                Attendance.objects.update_or_create(employee=emp, date=day, defaults={
                    'status': 'ABSENT', 'check_in': None, 'check_out': None, 'remarks': reason})
                marked.append(day)
            day += datetime.timedelta(days=1)
    if marked:
        span = f'{marked[0]:%d %b %Y}' if len(marked) == 1 else f'{marked[0]:%d %b} to {marked[-1]:%d %b %Y}'
        log_action(request, 'UPDATE', emp, details=f'Marked absent: {span} ({len(marked)} day(s)). {reason}')
        if emp.user_id:
            Notification.objects.create(recipient_id=emp.user_id, message=f'You were marked absent: {span}. {reason}'[:255], link='/attendance/')
    msg = f'{emp.full_name} marked absent for {len(marked)} day(s).'
    if kept:
        msg += f' {len(kept)} day(s) were already approved leave and were not changed.'
    (messages.success if marked else messages.warning)(request, msg)
    return redirect('leave_management')


urlpatterns = [path('leave/mark-absent/', mark_absent, name='mark_absent')]
