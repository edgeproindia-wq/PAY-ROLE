"""Shift allowance review: eligible shift days and allowance per employee for a month (read-only)."""
import calendar
import datetime
from decimal import Decimal

from django.shortcuts import render
from django.urls import path

from .attendance_control import Rules, employee_month, assignment_on
from .models import Attendance, Employee
from .permissions import company_owner_required

METHOD_LABEL = {'PER_DAY': 'Per working day', 'MONTHLY': 'Fixed monthly'}


def review_rows(company, year, month):
    start = datetime.date(year, month, 1)
    end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    rules = Rules(company)
    rows, total = [], Decimal('0')
    for e in Employee.objects.filter(company=company).order_by('first_name', 'last_name'):
        a = assignment_on(e, end) or assignment_on(e, start)
        recs = {r.date: r for r in Attendance.objects.filter(employee=e, date__range=(start, end))}
        s = employee_month(e, start, end, rules, recs)
        if not a and not s['allow_amount']:
            continue
        rate, method = None, 'PER_DAY'
        if a is not None:
            if a.allowance_amount is not None:
                rate, method = a.allowance_amount, a.allowance_method
            elif getattr(a.shift, 'allowance', None):
                rate = a.shift.allowance.amount_per_day
        rows.append({'e': e, 'shift': a.shift if a else None, 'method': METHOD_LABEL.get(method, method),
                     'rate': rate, 'days': s['allow_days'], 'amount': s['allow_amount']})
        total += s['allow_amount']
    return rows, total


@company_owner_required
def allowance_review(request):
    raw = request.GET.get('month', '')
    try:
        y, m = [int(x) for x in raw.split('-')]
        datetime.date(y, m, 1)
    except (ValueError, TypeError):
        t = datetime.date.today()
        y, m = t.year, t.month
    rows, total = review_rows(request.user.company, y, m)
    return render(request, 'shift_pages/allowance_review.html',
                  {'rows': rows, 'total': total, 'month': '%04d-%02d' % (y, m), 'label': datetime.date(y, m, 1).strftime('%B %Y')})


urlpatterns = [path('hr/shifts/allowance/', allowance_review, name='shift_allowance_review')]
