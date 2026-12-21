"""Bulk upload of salary structures from Excel / CSV (Salary Structure page).

Two steps, nothing is saved until the second one: "Check file" reads the sheet and reports every row, "Import" saves the good
rows. Employees come from the company only (scope_employees). An employee who already has a structure is skipped unless the
owner ticks "update", and is refused when they have dated salary revisions (payroll reads those; change them on Salary history)."""
import csv
import datetime
import io
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.urls import path
from django.views.decorators.http import require_POST

from .audit import log_action
from .employee_import import _cell, _date, _norm
from .models import Employee, SalaryStructure
from .permissions import company_owner_required, scope_employees

MAX_ROWS = 2000
MAX_BYTES = 5 * 1024 * 1024
LIMIT = Decimal('100000000')            # the amount boxes hold up to 99,999,999.99

COLUMNS = [  # key, heading, required, other accepted headings
    ('code', 'Employee ID', True, ['employee id', 'employee code', 'emp id', 'emp code', 'code', 'id']),
    ('name', 'Employee Name', False, ['employee name', 'name']),
    ('basic', 'Basic Salary', False, ['basic salary', 'basic']),
    ('hra', 'HRA', False, ['hra', 'house rent allowance']),
    ('conveyance', 'Conveyance Allowance', False, ['conveyance allowance', 'conveyance']),
    ('special_allowance', 'Special Allowance', False, ['special allowance']),
    ('other_allowance', 'Other Allowance', False, ['other allowance']),
    ('bonus', 'Bonus', False, ['bonus']),
    ('overtime', 'Overtime', False, ['overtime']),
    ('reimbursement', 'Reimbursement', False, ['reimbursement']),
    ('pf', 'PF Applicable', False, ['pf applicable', 'pf']),
    ('esi', 'ESI Applicable', False, ['esi applicable', 'esi']),
    ('pt', 'PT Applicable', False, ['pt applicable', 'pt']),
    ('tds', 'TDS Applicable', False, ['tds applicable', 'tds']),
    ('effective_from', 'Salary Effective Date', False, ['salary effective date', 'effective date', 'effective from']),
    ('transaction_date', 'Transaction Date', False, ['transaction date']),
    ('reference_no', 'Reference Number', False, ['reference number', 'reference no', 'reference']),
    ('remarks', 'Remarks', False, ['remarks']),
    ('gross', 'GROSS', False, ['gross', 'gross salary', 'monthly gross']),
]
MONEY = ('basic', 'hra', 'conveyance', 'special_allowance')
EXTRAS = ('other_allowance', 'bonus', 'overtime', 'reimbursement')
FLAGS = ('pf', 'esi', 'pt', 'tds')
YES = {'yes', 'y', 'true', '1', 'applicable'}
NO = {'no', 'n', 'false', '0', 'not applicable', 'na', 'n/a'}


def read_rows(upload):
    """(list of (line_number, dict), error message)."""
    if upload.size > MAX_BYTES:
        return [], 'The file is too big (max 5 MB).'
    name = upload.name.lower()
    try:
        if name.endswith('.xlsx'):
            from openpyxl import load_workbook
            ws = load_workbook(upload, read_only=True, data_only=True).worksheets[0]
            raw = [list(r) for r in ws.iter_rows(values_only=True)]
        elif name.endswith('.csv'):
            raw = list(csv.reader(io.StringIO(upload.read().decode('utf-8-sig', errors='replace'))))
        else:
            return [], 'Upload an Excel (.xlsx) or CSV file.'
    except Exception:
        return [], 'That file could not be read. Use the template, saved as .xlsx.'
    numbered = [(i + 1, r) for i, r in enumerate(raw) if any(_cell(c) for c in r)]
    if not numbered:
        return [], 'The file is empty.'
    code_names = ('employee id', 'employee code', 'emp id', 'emp code', 'code', 'id')
    for n, (_ln, r) in enumerate(numbered[:10]):          # headings may sit below a totals row (Namma sheet)
        if any(_norm(c) in code_names for c in r):
            numbered = numbered[n:]
            break
    header = [_norm(h) for h in numbered[0][1]]
    index = {}
    for key, label, _req, aliases in COLUMNS:
        for i, h in enumerate(header):
            if h == _norm(label) or h in aliases:
                index[key] = i
                break
    missing = [label for key, label, req, _ in COLUMNS if req and key not in index]
    if 'basic' not in index and 'gross' not in index:
        missing.append('Basic Salary (or GROSS)')
    gross_mode = 'gross' in index and 'basic' not in index
    if missing:
        return [], 'Missing column(s): ' + ', '.join(missing) + '. Download the template to see the expected columns.'
    if len(numbered) - 1 > MAX_ROWS:
        return [], f'Too many rows (max {MAX_ROWS}).'
    rows = []
    for line, r in numbered[1:]:
        d = {}
        for key, i in index.items():
            v = r[i] if i < len(r) else ''
            d[key] = _date(v) if key in ('effective_from', 'transaction_date') else _cell(v)
        if gross_mode:
            d['_gm'] = '1'
        rows.append((line, d))
    return rows, ''


def _amount(text):
    t = str(text).replace(',', '').replace('₹', '').replace('Rs.', '').replace('Rs', '').strip()
    if t == '':
        return Decimal('0')
    v = Decimal(t)                      # InvalidOperation for text
    if not v.is_finite():
        raise InvalidOperation
    return v


def _flag(text):
    t = str(text).strip().lower()
    if t == '' or t in YES:
        return True
    if t in NO:
        return False
    raise ValueError


def check_rows(request, rows, update_existing):
    """Work out what each row would do. Nothing is saved here."""
    from .salary_structure_actions import _is_simple
    emps = {e.employee_code.strip().lower(): e for e in scope_employees(request, Employee.objects.all())}
    have = {s.employee_id: s for s in SalaryStructure.objects.filter(employee__in=emps.values())}
    seen, out = set(), []
    for line, d in rows:
        code = d.get('code', '').strip()
        res = {'line': line, 'code': code, 'name': '', 'status': 'error', 'msg': '', 'data': None}
        if not code:
            res['msg'] = 'Employee ID is empty.'
            out.append(res)
            continue
        e = emps.get(code.lower())
        if e is None:
            res['msg'] = 'No employee with this ID in your company.'
            out.append(res)
            continue
        res['name'] = e.full_name
        if d.get('_gm'):                      # Namma sheet: Gross = Basic 50% + HRA 25% + Special (the rest); other columns are not read
            for k in EXTRAS + FLAGS + ('hra', 'conveyance', 'special_allowance'):
                d[k] = ''
            try:
                g = _amount(d.get('gross', ''))
                if g < 0 or g >= LIMIT:
                    raise InvalidOperation
            except InvalidOperation:
                res['msg'] = '"GROSS" is not a valid amount.'
                out.append(res)
                continue
            if g > 0:
                b = (g * Decimal('0.5')).quantize(Decimal('0.01'))
                h = (g * Decimal('0.25')).quantize(Decimal('0.01'))
                d['basic'], d['hra'], d['special_allowance'] = str(b), str(h), str(g - b - h)
        cells = [d.get(k, '') for k in MONEY + EXTRAS]
        if not any(str(c).strip() for c in cells):
            res.update(status='blank', msg='No amounts filled - ignored.')
            out.append(res)
            continue
        if e.pk in seen:
            res['msg'] = 'This employee appears more than once in the file.'
            out.append(res)
            continue
        seen.add(e.pk)
        errs, vals = [], {}
        for k in MONEY + EXTRAS:
            try:
                v = _amount(d.get(k, ''))
                if v < 0 or v >= LIMIT:
                    raise InvalidOperation
                vals[k] = v
            except InvalidOperation:
                errs.append(f'"{dict((c[0], c[1]) for c in COLUMNS)[k]}" is not a valid amount.')
        if not errs and vals['basic'] <= 0:
            errs.append('Basic Salary must be more than zero.')
        flags = {}
        for k in FLAGS:
            try:
                flags[k] = _flag(d.get(k, ''))
            except ValueError:
                errs.append(f'"{dict((c[0], c[1]) for c in COLUMNS)[k]}" must be Yes or No.')
        dates = {}
        for k in ('effective_from', 'transaction_date'):
            t = d.get(k, '')
            if t:
                try:
                    datetime.date.fromisoformat(t)
                except ValueError:
                    errs.append(f'"{dict((c[0], c[1]) for c in COLUMNS)[k]}" is not a date (use 2027-01-01 or 01-01-2027).')
            dates[k] = t or None
        ss = have.get(e.pk)
        if ss is not None:
            if not update_existing:
                res.update(status='skip', msg='Already has a salary structure - left as it is.')
                out.append(res)
                continue
            if not _is_simple(ss):
                errs.append('Has dated salary revisions - change it on the Salary history page.')
        if errs:
            res['msg'] = ' '.join(errs)
            out.append(res)
            continue
        details = {'extras': {k: str(vals[k]) for k in EXTRAS if vals[k]},
                   'deductions': {k: {'on': flags.get(k, False), 'amount': '', 'pct': {'pf': '12', 'esi': '0.75'}.get(k, '')} for k in FLAGS}}
        for k in ('advance', 'loan', 'other'):
            details['deductions'][k] = {'on': False, 'amount': '', 'pct': ''}
        details['source'] = 'bulk upload'
        res.update(status='update' if ss is not None else 'add', msg='Will be updated.' if ss is not None else 'Will be added.',
                   data={'emp': e, 'ss': ss, 'vals': vals, 'dates': dates, 'ref': d.get('reference_no', '')[:60],
                         'rem': d.get('remarks', '')[:200], 'details': details})
        out.append(res)
    return out


@company_owner_required
@require_POST
def salary_structure_bulk(request):
    upload = request.FILES.get('file')
    if upload is None:
        return JsonResponse({'ok': False, 'error': 'Choose a file first.'}, status=400)
    rows, err = read_rows(upload)
    if err:
        return JsonResponse({'ok': False, 'error': err}, status=400)
    update_existing = request.POST.get('update') == '1'
    result = check_rows(request, rows, update_existing)
    applied = 0
    if request.POST.get('step') == 'import':
        with transaction.atomic():
            for r in result:
                d = r['data']
                if not d:
                    continue
                v = d['vals']
                fields = dict(basic=v['basic'], hra=v['hra'], conveyance=v['conveyance'], special_allowance=v['special_allowance'],
                              effective_from=d['dates']['effective_from'], transaction_date=d['dates']['transaction_date'],
                              reference_no=d['ref'], remarks=d['rem'], details=d['details'])
                if d['ss'] is None:
                    obj = SalaryStructure.objects.create(employee=d['emp'], **fields)
                    log_action(request, 'CREATE', obj, details='Salary structure added by bulk upload')
                else:
                    obj = d['ss']
                    for k, val in fields.items():
                        setattr(obj, k, val)
                    obj.save()
                    log_action(request, 'UPDATE', obj, details='Salary structure updated by bulk upload')
                applied += 1
    counts = {s: sum(1 for r in result if r['status'] == s) for s in ('add', 'update', 'skip', 'blank', 'error')}
    return JsonResponse({'ok': True, 'applied': applied, 'counts': counts,
                         'rows': [{k: r[k] for k in ('line', 'code', 'name', 'status', 'msg')} for r in result if r['status'] != 'blank'][:500]})


@company_owner_required
def salary_structure_bulk_template(request):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = 'Salary Structures'
    ws.append([c[1] for c in COLUMNS])
    ws.append(['EP00123', 'Sowmiya Ramesh (example - delete this row)', 20000, 10000, 2000, 8000, 1000, 0, 0, 0, 'Yes', 'Yes', 'Yes', 'Yes', '2027-01-01', '2026-12-03', 'SAL-2026-001', 'Salary structure as per policy'])
    for e in scope_employees(request, Employee.objects.all()).order_by('employee_code'):
        ws.append([e.employee_code, e.full_name])
    for i, c in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='15803D' if c[2] else '64748B')
        ws.column_dimensions[cell.column_letter].width = max(14, len(c[1]) + 2)
    notes = wb.create_sheet('Instructions')
    for line in ['One row per employee. The sheet already lists your employees; type the amounts (monthly, in rupees) and delete the example row.',
                 'Green headings are required: Employee ID and Basic Salary. Employee Name is only to help you; it is not read.',
                 'Rows with no amounts are ignored. HRA, Conveyance, Special Allowance and the other earnings can be left empty (= 0).',
                 'PF / ESI / PT / TDS Applicable: Yes or No (empty = Yes). This is kept with the structure as a record.',
                 'Namma sheet: a file with Employee code and GROSS (no Basic Salary column) also works. Basic = 50% of Gross, HRA = 25%, Special Allowance = the rest.',
                 'Dates: 2027-01-01 or 01-01-2027.',
                 'Employees who already have a salary structure are skipped, unless you tick "Also update" when uploading.',
                 'Other Allowance, Bonus, Overtime and Reimbursement are saved as a record; payroll pays Basic, HRA, Conveyance and Special Allowance every month.']:
        notes.append([line])
    notes.column_dimensions['A'].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="salary_structure_template.xlsx"'
    return resp


urlpatterns = [
    path('salary_structure/bulk/', salary_structure_bulk, name='salary_structure_bulk'),
    path('salary_structure/bulk/template/', salary_structure_bulk_template, name='salary_structure_bulk_template'),
]
