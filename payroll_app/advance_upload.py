"""Load salary advances from the Excel (Employee code + "Advance salary" column, e.g. the Salary_Nov sheet).

Each amount becomes a Salary Advance that payroll recovers by itself: the full amount in the chosen pay month, or a smaller
"Monthly recovery" per month when that column is in the file. These advances were already paid to the employee, so no bank
journal is posted here. Nothing is saved until "Import" is pressed; a file already imported for the same month is not imported twice."""
import datetime
import math
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db import transaction
from django.shortcuts import render
from django.urls import path

from .audit import log_action
from .employee_import import _cell, _norm
from .models import Employee
from .models_features import Loan
from .permissions import company_owner_required, scope_employees

CODE_NAMES = ('employee id', 'employee code', 'emp id', 'emp code', 'code', 'id')


def _read(upload):
    """(rows [(line, code, amount, recovery)], error)."""
    if upload.size > 5 * 1024 * 1024:
        return [], 'The file is too big (max 5 MB).'
    if not upload.name.lower().endswith('.xlsx'):
        return [], 'Upload an Excel (.xlsx) file.'
    try:
        from openpyxl import load_workbook
        raw = [list(r) for r in load_workbook(upload, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True)]
    except Exception:
        return [], 'That file could not be read. Save it as .xlsx.'
    numbered = [(i + 1, r) for i, r in enumerate(raw) if any(_cell(c) for c in r)]
    start = next((n for n, (_l, r) in enumerate(numbered[:10]) if any(_norm(c) in CODE_NAMES for c in r)), None)
    if start is None:
        return [], 'No "Employee code" heading found in the first rows.'
    numbered = numbered[start:]
    head = [_norm(h) for h in numbered[0][1]]
    ci = next(i for i, h in enumerate(head) if h in CODE_NAMES)
    ai = next((i for i, h in enumerate(head) if h.startswith('advance')), None)
    ri = next((i for i, h in enumerate(head) if h.startswith('monthly recovery') or h.startswith('recovery')), None)
    if ai is None:
        return [], 'No "Advance salary" column found.'
    rows = []
    for line, r in numbered[1:]:
        g = lambda i: _cell(r[i]) if i is not None and i < len(r) else ''
        rows.append((line, g(ci), g(ai), g(ri)))
    return rows, ''


def _money(text):
    t = str(text).replace(',', '').replace('Rs.', '').replace('Rs', '').strip()
    if t == '':
        return Decimal('0')
    v = Decimal(t)
    if not v.is_finite() or v < 0 or v >= Decimal('100000000'):
        raise InvalidOperation
    return v


def check(request, rows, month_start):
    emps = {e.employee_code.strip().lower(): e for e in scope_employees(request, Employee.objects.all())}
    tag = f'Excel upload {month_start:%Y-%m}'
    out, seen = [], set()
    for line, code, amt, rec in rows:
        res = {'line': line, 'code': code, 'name': '', 'status': 'error', 'msg': '', 'amount': None, 'recovery': None, 'emp': None}
        e = emps.get(code.strip().lower()) if code.strip() else None
        if e is None:
            res['msg'] = 'No employee with this code in your company.'
            out.append(res)
            continue
        res['name'] = e.full_name
        try:
            a = _money(amt)
            r = _money(rec) if str(rec).strip() else a
        except InvalidOperation:
            res['msg'] = 'The amount is not a valid number.'
            out.append(res)
            continue
        if a <= 0:
            res.update(status='blank', msg='No advance - ignored.')
        elif e.pk in seen:
            res['msg'] = 'This employee appears more than once.'
        elif Loan.objects.filter(company=e.company, employee=e, loan_type='SALARY_ADVANCE', notes=tag).exists():
            res.update(status='skip', msg='Already imported for this month - left as it is.')
        else:
            seen.add(e.pk)
            r = min(r if r > 0 else a, a)
            res.update(status='add', msg=f'Advance {a}; recovered {r} a month.', amount=a, recovery=r, emp=e)
        out.append(res)
    return out


@company_owner_required
def advance_upload(request):
    ctx = {'month': datetime.date.today().strftime('%Y-%m')}
    if request.method == 'POST':
        ctx['month'] = request.POST.get('month') or ctx['month']
        upload = request.FILES.get('file')
        try:
            month_start = datetime.datetime.strptime(ctx['month'], '%Y-%m').date()
        except ValueError:
            messages.error(request, 'Choose the pay month.')
            return render(request, 'advance_upload.html', ctx)
        if upload is None:
            messages.error(request, 'Choose the Excel file first.')
            return render(request, 'advance_upload.html', ctx)
        rows, err = _read(upload)
        if err:
            messages.error(request, err)
            return render(request, 'advance_upload.html', ctx)
        result = check(request, rows, month_start)
        applied = 0
        if request.POST.get('step') == 'import':
            company = request.user.company
            with transaction.atomic():
                for r in result:
                    if r['status'] != 'add':
                        continue
                    e = r['emp']
                    n = Loan.objects.filter(company=company, employee=e, loan_type='SALARY_ADVANCE').count() + 1
                    ref = f'ADV-{e.employee_code}-{n:03d}'
                    while Loan.objects.filter(company=company, reference_no=ref).exists():
                        n += 1
                        ref = f'ADV-{e.employee_code}-{n:03d}'
                    loan = Loan.objects.create(company=company, employee=e, reference_no=ref, loan_type='SALARY_ADVANCE', loan_amount=r['amount'],
                                               interest_rate=0, tenure_months=int(math.ceil(r['amount'] / r['recovery'])), emi_amount=r['recovery'],
                                               start_date=month_start, status='ACTIVE', approved_by=request.user, disbursed_on=month_start,
                                               disbursed_by=request.user, notes=f'Excel upload {month_start:%Y-%m}')
                    log_action(request, 'CREATE', loan, details=f'Salary advance {ref} loaded from Excel', company=company)
                    applied += 1
            messages.success(request, f'{applied} salary advance(s) saved. Payroll for {month_start:%B %Y} will recover them.')
            result = check(request, rows, month_start)
        ctx.update(result=result, applied=applied, counts={s: sum(1 for r in result if r['status'] == s) for s in ('add', 'skip', 'blank', 'error')})
    return render(request, 'advance_upload.html', ctx)


urlpatterns = [path('hr/advances/upload/', advance_upload, name='hr_advance_upload')]
