"""Manual employee ledger pages: list, sheet, save, Excel and PDF export, and the employee's own view."""
import io
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views.decorators.http import require_POST

from .audit import log_action
from .ledger_models import EmployeeLedger, LedgerEntry, default_columns
from .models import Employee
from .permissions import company_owner_required

MAX_ROWS = 3000
MAX_COLS = 40
MONEY_MAX = Decimal('99999999999.99')
TWO = Decimal('0.01')


def _fy_choices():
    import datetime
    t = datetime.date.today()
    start = t.year if t.month >= 4 else t.year - 1
    return [f'{y}-{str(y + 1)[2:]}' for y in (start + 1, start, start - 1)]


def _dec(v):
    """Blank -> 0. Commas allowed. Raises ValueError on anything that is not a clean non-negative amount."""
    s = str(v if v is not None else '').replace(',', '').strip()
    if s == '':
        return Decimal('0')
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(f'"{s[:20]}" is not a number.')
    if not d.is_finite() or d < 0 or d > MONEY_MAX:
        raise ValueError('Amounts must be zero or more.')
    return d.quantize(TWO)


def _clean_columns(raw):
    out, seen = [], set()
    if not isinstance(raw, list) or not raw or len(raw) > MAX_COLS:
        raise ValueError('The sheet needs between 1 and %d columns.' % MAX_COLS)
    for c in raw:
        n = str((c or {}).get('n', '')).strip()[:30]
        t = 'D' if (c or {}).get('t') == 'D' else 'E'
        if not n:
            raise ValueError('A column has no name.')
        if n.lower() in seen:
            raise ValueError(f'Two columns are named "{n}".')
        seen.add(n.lower())
        out.append({'n': n, 't': t})
    return out


def _totals(columns, amounts):
    e = d = Decimal('0')
    kinds = {c['n']: c['t'] for c in columns}
    for name, val in amounts.items():
        if name not in kinds:
            continue
        if kinds[name] == 'D':
            d += Decimal(val)
        else:
            e += Decimal(val)
    return e, d, e - d


def _ledger(request, pk):
    return get_object_or_404(EmployeeLedger, pk=pk, company=request.user.company)


def _summary(ledger):
    qs = ledger.entries.filter(is_void=False)
    e = sum((x.earnings for x in qs), Decimal('0'))
    d = sum((x.deductions for x in qs), Decimal('0'))
    return qs.count(), e, d, e - d


# ------------------------------------------------------------------ list / create
@company_owner_required
def ledger_list(request):
    company = request.user.company
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()[:120]
        ref = request.POST.get('reference_no', '').strip()[:40]
        fy = request.POST.get('financial_year', '').strip()[:9]
        if not (name and ref and fy):
            messages.error(request, 'Ledger name, reference number and financial year are required.')
            return redirect('ledger_list')
        try:
            with transaction.atomic():
                led = EmployeeLedger.objects.create(company=company, name=name, reference_no=ref, financial_year=fy,
                                                    period=request.POST.get('period', '').strip()[:40],
                                                    description=request.POST.get('description', '').strip()[:500],
                                                    created_by=request.user)
        except IntegrityError:
            messages.error(request, f'A ledger with reference {ref} already exists.')
            return redirect('ledger_list')
        log_action(request, 'CREATE', led, details=f'Ledger {ref} created', company=company)
        messages.success(request, 'Ledger created. Add your rows below.')
        return redirect('ledger_sheet', pk=led.pk)
    qs = EmployeeLedger.objects.filter(company=company)
    q = request.GET.get('q', '').strip()
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(name__icontains=q) | Q(reference_no__icontains=q))
    if request.GET.get('status') in ('ACTIVE', 'CLOSED'):
        qs = qs.filter(status=request.GET['status'])
    if request.GET.get('fy'):
        qs = qs.filter(financial_year=request.GET['fy'])
    rows = []
    for l in qs:
        n, e, d, net = _summary(l)
        rows.append({'l': l, 'n': n, 'e': e, 'd': d, 'net': net})
    fys = list(EmployeeLedger.objects.filter(company=company).values_list('financial_year', flat=True).distinct())
    return render(request, 'ledgers/ledger_list.html', {'rows': rows, 'q': q, 'fy_choices': sorted(set(fys) | set(_fy_choices()), reverse=True),
                                                         'status': request.GET.get('status', ''), 'fy': request.GET.get('fy', '')})


# ------------------------------------------------------------------ sheet
def _opts(request, model_name):
    """Active names from the Organisation set-up (departments, designations, branches) of this company, for the drop-downs."""
    from . import org_models
    M = getattr(org_models, model_name)
    return list(M.objects.filter(company=request.user.company, is_active=True).order_by('name').values_list('name', flat=True))


@company_owner_required
def ledger_sheet(request, pk):
    led = _ledger(request, pk)
    employees = []
    for e in Employee.objects.filter(company=request.user.company).select_related('org_allocation__branch', 'org_allocation__department', 'org_allocation__designation').order_by('employee_code'):
        al = getattr(e, 'org_allocation', None)
        employees.append({'code': e.employee_code, 'name': e.full_name,
                          'dept': (al.department.name if al and al.department else e.department) or '',
                          'desig': (al.designation.name if al and al.designation else e.designation) or '',
                          'branch': (al.branch.name if al and al.branch else '') or '',
                          'doj': e.date_of_joining.isoformat() if e.date_of_joining else ''})
    rows = [{'eid': e.pk, 'id': e.emp_code, 'name': e.emp_name, 'date': e.entry_date.isoformat() if e.entry_date else '', 'eff': e.effective_from.isoformat() if e.effective_from else '', 'dept': e.emp_department, 'desig': e.emp_designation, 'branch': e.emp_branch, 'doj': e.joining_date.isoformat() if e.joining_date else '',
             'ref': e.reference, 'rem': e.remarks, 'v': {k: str(v) for k, v in e.amounts.items()}}
            for e in led.entries.filter(is_void=False)]
    from .salary_mgmt import seed_defaults
    from .salary_mgmt_models import SalaryTemplate
    seed_defaults(request.user.company)
    templates = [{'id': t.pk, 'name': t.name} for t in SalaryTemplate.objects.filter(company=request.user.company, is_active=True)]
    return render(request, 'ledgers/ledger_sheet.html', {
        'ledger': led, 'employees': employees, 'templates': templates, 'opt_depts': _opts(request, 'Department'),
        'opt_desigs': _opts(request, 'Designation'), 'opt_branches': _opts(request, 'Branch'), 'fy_choices': _fy_choices(),
        'columns_json': json.dumps(led.columns), 'rows_json': json.dumps(rows), 'locked': led.status == 'CLOSED'})


@company_owner_required
@require_POST
def ledger_save(request, pk):
    led = _ledger(request, pk)
    try:
        body = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': 'Could not read the sheet.'}, status=400)
    if led.status == 'CLOSED' and body.get('status') != 'ACTIVE':
        return JsonResponse({'ok': False, 'error': 'This ledger is closed. Reopen it to make changes.'}, status=409)
    try:
        columns = _clean_columns(body.get('columns'))
        name = str(body.get('name', '')).strip()[:120]
        ref = str(body.get('reference_no', '')).strip()[:40]
        fy = str(body.get('financial_year', '')).strip()[:9]
        if not (name and ref and fy):
            raise ValueError('Ledger name, reference number and financial year are required.')
        raw_rows = body.get('rows') or []
        if len(raw_rows) > MAX_ROWS:
            raise ValueError(f'A ledger can hold up to {MAX_ROWS} rows.')
        import datetime
        company = request.user.company
        by_code = {e.employee_code.lower(): e for e in Employee.objects.filter(company=company)}
        existing = {e.pk: e for e in led.entries.filter(is_void=False)}
        prepared, seen_eids = [], set()
        for i, r in enumerate(raw_rows, start=1):
            code = str(r.get('id', '')).strip()[:30]
            nm = str(r.get('name', '')).strip()[:120]
            emp = by_code.get(code.lower()) if code else None
            if emp and not nm:
                nm = emp.full_name
            amounts = {}
            for c in columns:
                try:
                    v = _dec((r.get('v') or {}).get(c['n']))
                except ValueError as ex:
                    raise ValueError(f'Row {i}, {c["n"]}: {ex}')
                if v != 0:
                    amounts[c['n']] = str(v)
            dt = None
            if str(r.get('date', '')).strip():
                try:
                    dt = datetime.date.fromisoformat(str(r['date']).strip())
                except ValueError:
                    raise ValueError(f'Row {i}: the date is not valid.')
            eff = None
            if str(r.get('eff', '')).strip():
                try:
                    eff = datetime.date.fromisoformat(str(r['eff']).strip())
                except ValueError:
                    raise ValueError(f'Row {i}: the salary effective date is not valid.')
            doj = None
            if str(r.get('doj', '')).strip():
                try:
                    doj = datetime.date.fromisoformat(str(r['doj']).strip())
                except ValueError:
                    raise ValueError(f'Row {i}: the joining date is not valid.')
            det = (str(r.get('dept', '')).strip()[:120], str(r.get('desig', '')).strip()[:120], str(r.get('branch', '')).strip()[:120], doj)
            if not (code or nm) and not amounts:
                continue                                    # a completely empty row is ignored
            if not (code or nm):
                raise ValueError(f'Row {i}: enter an employee ID or name.')
            eid = r.get('eid')
            if eid is not None:
                try:
                    eid = int(eid)
                except (TypeError, ValueError):
                    eid = None
            if eid is not None and eid not in existing:
                eid = None                                  # only this ledger's own entries can be updated
            if eid in seen_eids:
                eid = None
            if eid is not None:
                seen_eids.add(eid)
            prepared.append((eid, emp, code, nm, dt, eff, det, str(r.get('ref', '')).strip()[:60], str(r.get('rem', '')).strip()[:200], amounts))
    except ValueError as ex:
        return JsonResponse({'ok': False, 'error': str(ex)}, status=400)

    added = changed = voided = 0
    try:
        with transaction.atomic():
            led.name, led.reference_no, led.financial_year = name, ref, fy
            led.period = str(body.get('period', '')).strip()[:40]
            led.columns = columns
            led.save()
            for eid, emp, code, nm, dt, eff, det, reference, rem, amounts in prepared:
                e_, d_, n_ = _totals(columns, amounts)
                if eid is None:
                    LedgerEntry.objects.create(ledger=led, employee=emp, emp_code=code, emp_name=nm, entry_date=dt, effective_from=eff, emp_department=det[0], emp_designation=det[1], emp_branch=det[2], joining_date=det[3], reference=reference,
                                               remarks=rem, amounts=amounts, earnings=e_, deductions=d_, net=n_)
                    added += 1
                else:
                    en = existing[eid]
                    new = dict(employee=emp, emp_code=code, emp_name=nm, entry_date=dt, effective_from=eff, emp_department=det[0], emp_designation=det[1], emp_branch=det[2], joining_date=det[3], reference=reference, remarks=rem,
                               amounts=amounts, earnings=e_, deductions=d_, net=n_)
                    if any(getattr(en, k) != v for k, v in new.items()):
                        for k, v in new.items():
                            setattr(en, k, v)
                        en.save()
                        changed += 1
            for eid, en in existing.items():
                if eid not in seen_eids:
                    en.is_void = True
                    en.save(update_fields=['is_void', 'updated_at'])
                    voided += 1
    except IntegrityError:
        return JsonResponse({'ok': False, 'error': f'Another ledger already uses reference {ref}.'}, status=400)
    log_action(request, 'UPDATE', led, details=f'Ledger sheet saved: {added} added, {changed} changed, {voided} voided', company=request.user.company)
    rows = [{'eid': e.pk, 'id': e.emp_code, 'name': e.emp_name, 'date': e.entry_date.isoformat() if e.entry_date else '', 'eff': e.effective_from.isoformat() if e.effective_from else '', 'dept': e.emp_department, 'desig': e.emp_designation, 'branch': e.emp_branch, 'doj': e.joining_date.isoformat() if e.joining_date else '',
             'ref': e.reference, 'rem': e.remarks, 'v': {k: str(v) for k, v in e.amounts.items()}} for e in led.entries.filter(is_void=False)]
    return JsonResponse({'ok': True, 'added': added, 'changed': changed, 'voided': voided, 'rows': rows})


@company_owner_required
@require_POST
def ledger_status(request, pk):
    led = _ledger(request, pk)
    led.status = 'CLOSED' if led.status == 'ACTIVE' else 'ACTIVE'
    led.save(update_fields=['status', 'updated_at'])
    log_action(request, 'UPDATE', led, details=f'Ledger {led.get_status_display().lower()}', company=request.user.company)
    messages.success(request, f'Ledger is now {led.get_status_display().lower()}.')
    return redirect('ledger_sheet', pk=led.pk)


# ------------------------------------------------------------------ exports
def _table(led):
    cols = led.columns
    head = ['#', 'Employee ID', 'Name', 'Date', 'Reference'] + [c['n'] for c in cols] + ['Earnings', 'Deductions', 'Net', 'Remarks']
    body, sums = [], [Decimal('0')] * len(cols)
    E = D = Decimal('0')
    for i, e in enumerate(led.entries.filter(is_void=False), start=1):
        vals = [Decimal(e.amounts.get(c['n'], '0')) for c in cols]
        sums = [a + b for a, b in zip(sums, vals)]
        E += e.earnings
        D += e.deductions
        body.append([i, e.emp_code, e.emp_name, e.entry_date.strftime('%d-%m-%Y') if e.entry_date else '', e.reference] + vals + [e.earnings, e.deductions, e.net, e.remarks])
    foot = ['', '', 'TOTAL', '', ''] + sums + [E, D, E - D, '']
    return head, body, foot


def _safe(s):
    return ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in s)[:40] or 'ledger'


@company_owner_required
def ledger_export_xlsx(request, pk):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    led = _ledger(request, pk)
    head, body, foot = _table(led)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Ledger'
    ws.append([f'{led.name} ({led.reference_no})'])
    ws.append([f'{request.user.company.name}  |  FY {led.financial_year}  |  {led.period}'])
    ws.append([])
    ws.append(head)
    hr = ws.max_row
    for c in ws[hr]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F9347')
        c.alignment = Alignment(horizontal='center')
    for r in body:
        ws.append([float(x) if isinstance(x, Decimal) else self_safe(x) for x in r])
    ws.append([float(x) if isinstance(x, Decimal) else x for x in foot])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    ws['A1'].font = Font(bold=True, size=14)
    for row in ws.iter_rows(min_row=hr + 1):
        for c in row:
            if isinstance(c.value, float):
                c.number_format = '#,##0.00'
    for i, w in enumerate([5, 14, 24, 12, 14] + [14] * (len(head) - 5), start=1):
        ws.column_dimensions[ws.cell(row=hr, column=i).column_letter].width = w
    ws.freeze_panes = ws.cell(row=hr + 1, column=4)
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="ledger_{_safe(led.reference_no)}.xlsx"'
    log_action(request, 'UPDATE', led, details='Ledger exported to Excel', company=request.user.company)
    return resp


def self_safe(x):
    """Stop a typed cell such as =SUM(...) from running as a formula when the file is opened in Excel."""
    if isinstance(x, str) and x[:1] in ('=', '+', '-', '@'):
        return "'" + x
    return x


@company_owner_required
def ledger_export_pdf(request, pk):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    led = _ledger(request, pk)
    head, body, foot = _table(led)
    keep = [0, 1, 2] + list(range(5, len(head) - 1))          # drop Date/Reference/Remarks columns to fit the page
    def money(x):
        return f'{x:,.2f}' if isinstance(x, Decimal) else str(x)
    data = [[head[i] for i in keep]] + [[money(r[i]) for i in keep] for r in body] + [[money(foot[i]) for i in keep]]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm, topMargin=10 * mm, bottomMargin=10 * mm)
    ss = getSampleStyleSheet()
    t = Table(data, repeatRows=1)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f9347')), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                           ('FONTSIZE', (0, 0), (-1, -1), 6.5), ('GRID', (0, 0), (-1, -1), .25, colors.HexColor('#cfd6dd')),
                           ('ALIGN', (3, 1), (-1, -1), 'RIGHT'), ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                           ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#eef6f0'))]))
    from xml.sax.saxutils import escape
    doc.build([Paragraph(escape(f'{led.name} ({led.reference_no})'), ss['Title']),
               Paragraph(escape(f'{request.user.company.name} | FY {led.financial_year} | {led.period}'), ss['Normal']), Spacer(1, 6), t])
    resp = HttpResponse(buf.getvalue(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="ledger_{_safe(led.reference_no)}.pdf"'
    log_action(request, 'UPDATE', led, details='Ledger exported to PDF', company=request.user.company)
    return resp


# ------------------------------------------------------------------ employee's own view
@login_required
def my_ledger(request):
    if request.user.role != 'EMPLOYEE':
        raise PermissionDenied
    emp = getattr(request.user, 'employee_profile', None)
    entries = []
    if emp is not None:
        entries = list(LedgerEntry.objects.filter(employee=emp, is_void=False, ledger__company=emp.company).select_related('ledger').order_by('-entry_date', '-id'))
    return render(request, 'ledgers/my_ledger.html', {'entries': entries})


@company_owner_required
def ledger_fill(request):
    """Work out a new joiner's earnings and deductions from a salary template and a monthly CTC (nothing is saved)."""
    from .salary_calc import compute_breakup, employee_deduction_estimate
    from .salary_mgmt import seed_defaults, template_lines
    from .salary_mgmt_models import SalaryTemplate
    company = request.user.company
    seed_defaults(company)
    t = SalaryTemplate.objects.filter(company=company, is_active=True, pk=request.GET.get('template') or 0).first()
    if t is None:
        return JsonResponse({'ok': False, 'error': 'Pick a salary template.'}, status=400)
    try:
        ctc = Decimal((request.GET.get('ctc') or '').replace(',', '').strip())
        if ctc <= 0 or ctc > MONEY_MAX:
            raise InvalidOperation
        if request.GET.get('per') == 'annual':
            ctc = ctc / 12
    except (InvalidOperation, ValueError):
        return JsonResponse({'ok': False, 'error': 'Enter the CTC as a number greater than zero.'}, status=400)
    b = compute_breakup(company, template_lines(t), ctc)
    if b['errors']:
        return JsonResponse({'ok': False, 'error': ' '.join(b['errors'])}, status=400)
    names = {'BASIC': 'Basic', 'HRA': 'HRA', 'CONVEYANCE': 'Conveyance', 'SPECIAL': 'Special Allowance'}
    earnings = {}
    for e in b['earnings']:
        earnings[names.get(e['code'], e['name'])] = str(e['amount'])
    est = employee_deduction_estimate(company, b['gross'], b['basic'])
    deductions = {'PF': str(est['pf']), 'ESI': str(est['esi']), 'Prof. Tax': str(est['pt']), 'TDS': str(est['tds'])}
    return JsonResponse({'ok': True, 'earnings': earnings, 'deductions': deductions, 'gross': str(b['gross']), 'ctc': str(b['ctc'])})


urlpatterns = [
    path('ledgers/', ledger_list, name='ledger_list'),
    path('ledgers/fill/', ledger_fill, name='ledger_fill'),
    path('ledgers/<int:pk>/', ledger_sheet, name='ledger_sheet'),
    path('ledgers/<int:pk>/save/', ledger_save, name='ledger_save'),
    path('ledgers/<int:pk>/status/', ledger_status, name='ledger_status'),
    path('ledgers/<int:pk>/export.xlsx', ledger_export_xlsx, name='ledger_export_xlsx'),
    path('ledgers/<int:pk>/export.pdf', ledger_export_pdf, name='ledger_export_pdf'),
    path('my-ledger/', my_ledger, name='my_ledger'),
]
