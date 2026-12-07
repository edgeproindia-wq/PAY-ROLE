"""Payslip additions: masked bank account, UAN, department, paid and LOP days, employer contributions, year-to-date totals,
and a bulk download of every payslip of a month."""
import datetime
import io
import re
import zipfile
from decimal import Decimal

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import path

from .audit import log_action
from .permissions import company_owner_required

D0 = Decimal('0.00')


def mask_account(number):
    """XXXXXX1234 : only the last four digits are shown."""
    digits = (number or '').strip()
    if not digits:
        return '-'
    return 'X' * max(len(digits) - 4, 0) + digits[-4:]


def _month_start(label):
    try:
        return datetime.datetime.strptime((label or '').strip(), '%B %Y').date()
    except ValueError:
        return None


def payslip_extras(line):
    from .models import PayrollRunLine
    from .statutory_rules import employee_contributions
    emp = line.employee
    month = _month_start(line.payroll_run.month)
    try:
        profile = emp.statutory_profile
    except Exception:
        profile = None
    days = line.days_in_month or 0
    lop = Decimal(line.lop_days or 0)
    out = {
        'uan': (profile.uan if profile and profile.uan else ''), 'department': emp.department or '-',
        'bank_name': emp.bank_name or '', 'account_masked': mask_account(emp.bank_account_no),
        'paid_days': Decimal(days) - lop if days else D0, 'lop_days': lop,
        'employer': {'epf': D0, 'eps': D0, 'edli_admin': D0, 'esi': D0},
        'ytd': {'earnings': D0, 'deductions': D0, 'net': D0, 'pf': D0, 'tds': D0, 'from': None, 'to': month},
    }
    if month:
        end = month.replace(day=28) + datetime.timedelta(days=4)
        end = (end - datetime.timedelta(days=end.day))
        c = employee_contributions(line.basic, line.gross_salary, month, end, emp.company)
        if line.pf:
            out['employer'].update(epf=c['epf'], eps=c['eps'], edli_admin=c['edli'] + c['admin'])
        if line.esi:
            out['employer']['esi'] = c['esi_employer']
        fy = month.year if month.month >= 4 else month.year - 1
        first = datetime.date(fy, 4, 1)
        out['ytd']['from'] = first
        runs = PayrollRunLine.objects.filter(employee=emp, payroll_run__status='RELEASED').select_related('payroll_run')
        for l in list(runs) + ([] if line.payroll_run.status == 'RELEASED' else [line]):
            m = _month_start(l.payroll_run.month)
            if m and first <= m <= month:
                out['ytd']['earnings'] += l.total_earnings
                out['ytd']['deductions'] += l.total_deductions
                out['ytd']['net'] += l.net_pay
                out['ytd']['pf'] += l.pf
                out['ytd']['tds'] += l.tds
    return out


@company_owner_required
def bulk_zip(request):
    """Every released payslip of one month as PDF files in a single ZIP."""
    from .pdf import build_payslip_pdf
    from .views import _scoped_released_lines
    month = (request.GET.get('month') or '').strip()
    lines = list(_scoped_released_lines(request).filter(payroll_run__month=month).order_by('employee__employee_code')) if month else []
    if not lines:
        messages.error(request, 'Choose a month that has released payslips.')
        return redirect('download_pdf')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for l in lines:
            name = re.sub(r'[^A-Za-z0-9._-]+', '_', f'{l.employee.employee_code}_{l.payslip_number or l.pk}') + '.pdf'
            z.writestr(name, build_payslip_pdf(l))
    log_action(request, 'OTHER', details=f'Bulk payslips downloaded for {month} ({len(lines)} payslips)')
    resp = HttpResponse(buf.getvalue(), content_type='application/zip')
    resp['Content-Disposition'] = 'attachment; filename="payslips_%s.zip"' % re.sub(r'[^A-Za-z0-9]+', '_', month)
    return resp


urlpatterns = [path('payslips/bulk-zip/', bulk_zip, name='payslips_bulk_zip')]
