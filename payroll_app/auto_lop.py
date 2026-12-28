"""Automatic loss of pay for working days with no attendance at all.

A day becomes LOP on its own when ALL of these are true (nothing is typed in by hand):
  * it is a working day for that employee (not a weekly off or holiday in the employee's own calendar / week-off pattern)
  * the employee has no attendance record for the day (no punch, no manual Present / Absent / Leave entry)
  * the employee has no approved leave covering the day (paid leave is paid; approved unpaid leave is counted by the leave rule)
  * the day is in the past and on or after the joining date, and not after the last working day in a Full & Final settlement
  * the biometric machine was in use that day: at least one punch from the company, so a day the machine or the sync was
    down is not held against anybody
  * the employee uses the biometric machine (has at least one stored punch), so staff who are marked by hand are not touched
"""
import datetime
import zoneinfo
from decimal import Decimal

from django.db.models.functions import TruncDate
from django.utils import timezone

IST = zoneinfo.ZoneInfo('Asia/Kolkata')


def auto_lop_days(employee, start, end):
    from .attendance_control import Rules
    from .biometric_models import BiometricPunch
    from .models import Attendance, FullFinalSettlement, LeaveRequest
    one = datetime.timedelta(days=1)
    last = min(end, timezone.localdate() - one)
    doj = employee.date_of_joining
    first = max(start, doj) if doj else start
    s = (FullFinalSettlement.objects.filter(employee=employee, last_working_day__gte=start, last_working_day__lt=end)
         .order_by('-created_at', '-pk').first())
    if s:
        last = min(last, s.last_working_day)
    if last < first:
        return Decimal('0')
    lo = datetime.datetime.combine(first, datetime.time.min, tzinfo=IST)
    hi = datetime.datetime.combine(last + one, datetime.time.min, tzinfo=IST)
    if not BiometricPunch.objects.filter(employee=employee, punched_at__lt=hi).exists():
        return Decimal('0')
    machine_days = set(BiometricPunch.objects.filter(company=employee.company, punched_at__gte=lo, punched_at__lt=hi)
                       .annotate(d=TruncDate('punched_at', tzinfo=IST)).values_list('d', flat=True).distinct())
    if not machine_days:
        return Decimal('0')
    marked = set(Attendance.objects.filter(employee=employee, date__range=(first, last)).values_list('date', flat=True))
    leave = set()
    for lv in LeaveRequest.objects.filter(employee=employee, status='APPROVED', from_date__lte=last, to_date__gte=first):
        d = max(lv.from_date, first)
        while d <= min(lv.to_date, last):
            leave.add(d)
            d += one
    rules = Rules(employee.company)
    n = 0
    d = first
    while d <= last:
        if d in machine_days and d not in marked and d not in leave and rules.kind(employee, d) == 'WORKING':
            n += 1
        d += one
    return Decimal(n)
