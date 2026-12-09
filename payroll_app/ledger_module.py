"""Leave ledger and payroll detail rows."""
import csv
import datetime
from collections import OrderedDict, defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib import messages
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone

from .attendance_models import LeaveEncashment, LeavePolicy
from .audit import log_action
from .models import Employee, LeaveRequest, PayrollRunLine
from .models_ledger import LeaveLedgerEntry, PayrollDetail
from .permissions import company_owner_required

D0 = Decimal('0')
CENT = Decimal('0.01')
LABELS = dict(LeaveRequest.LEAVE_TYPE_CHOICES)


def q1(v):
    return Decimal(v).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


def q2(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ leave ledger
def _leave_types(company):
    from .leave import entitlement_for
    ent = entitlement_for(company)
    pols = {p.leave_type: p for p in LeavePolicy.objects.filter(company=company)}
    types = OrderedDict((k, ent[k]) for k in ent)
    for k in pols:
        types.setdefault(k, 0)
    return types, pols, ent


def system_entries(emp, year, today=None, ctx=None):
    """The entries the leave rules produce for one employee and year: credits, carry-forward, leave taken, encashed."""
    today = today or timezone.localdate()
    types, pols, ent = ctx or _leave_types(emp.company)
    out = []
    reqs = list(LeaveRequest.objects.filter(employee=emp, status='APPROVED', from_date__year__in=[year, year - 1]))
    encs = list(LeaveEncashment.objects.filter(employee=emp, status__in=['APPROVED', 'PAID'], year__in=[year, year - 1]))
    for lt in types:
        pol = pols.get(lt)
        annual = Decimal(pol.annual_days) if pol else Decimal(ent.get(lt, 0))
        monthly = bool(pol and pol.accrual == 'MONTHLY')
        cf_max = Decimal(pol.carry_forward_max) if pol else D0
        jan = datetime.date(year, 1, 1)
        if monthly:
            months = 12 if year < today.year else (today.month if year == today.year else 0)
            for m in range(1, months + 1):
                part = q1(annual * m / 12) - q1(annual * (m - 1) / 12)
                if part:
                    out.append((lt, datetime.date(year, m, 1), 'CREDIT', part, '', f'Monthly credit {datetime.date(year, m, 1):%b %Y}'))
        elif annual:
            out.append((lt, jan, 'CREDIT', annual, '', 'Yearly credit'))
        if cf_max:
            prev_taken = sum((Decimal(r.days) for r in reqs if r.leave_type == lt and r.from_date.year == year - 1), D0)
            prev_enc = sum((e.days for e in encs if e.leave_type == lt and e.year == year - 1), D0)
            carried = min(max(annual - prev_taken - prev_enc, D0), cf_max)
            if carried:
                out.append((lt, jan, 'CARRY', q1(carried), '', f'Carried forward from {year - 1}'))
        for r in reqs:
            if r.leave_type == lt and r.from_date.year == year:
                out.append((lt, r.from_date, 'USED', -Decimal(r.days), f'LR:{r.pk}', f'{r.from_date:%d %b} to {r.to_date:%d %b}'))
        for e in encs:
            if e.leave_type == lt and e.year == year:
                out.append((lt, e.created_at.date(), 'ENCASH', -Decimal(e.days), f'EN:{e.pk}', f'Encashment ({e.get_status_display()})'))
    return out


@transaction.atomic
def rebuild_employee(emp, year, today=None, ctx=None):
    """Re-create the system entries of one employee and year. Opening balances and adjustments typed by the owner are kept."""
    LeaveLedgerEntry.objects.filter(employee=emp, year=year).exclude(kind__in=('OPENING', 'ADJUST')).delete()
    LeaveLedgerEntry.objects.bulk_create([
        LeaveLedgerEntry(company=emp.company, employee=emp, leave_type=lt, year=year, entry_date=d, kind=k, days=days, source=src, note=note[:255])
        for lt, d, k, days, src, note in system_entries(emp, year, today, ctx)])


def rebuild_company(company, year):
    ctx = _leave_types(company)
    n = 0
    for emp in Employee.objects.filter(company=company).exclude(employment_status__in=('RESIGNED', 'TERMINATED')).select_related('company'):
        rebuild_employee(emp, year, ctx=ctx)
        n += 1
    return n


def _refresh(employee_id, year):
    """Keep the ledger of an employee in step when leave changes - only for years the ledger is already used for."""
    try:
        if LeaveLedgerEntry.objects.filter(employee_id=employee_id, year=year).exists():
            rebuild_employee(Employee.objects.select_related('company').get(pk=employee_id), year)
    except Exception:
        pass


@receiver(post_save, sender=LeaveRequest)
@receiver(post_delete, sender=LeaveRequest)
def _leave_changed(sender, instance, **kwargs):
    d = instance.from_date
    year = d.year if hasattr(d, 'year') else int(str(d)[:4])        # a date given as text still works
    _refresh(instance.employee_id, year)


@receiver(post_save, sender=LeaveEncashment)
@receiver(post_delete, sender=LeaveEncashment)
def _encash_changed(sender, instance, **kwargs):
    _refresh(instance.employee_id, int(instance.year))


def balances(company, year):
    """{employee: {leave_type: {kind: days}}} from the ledger."""
    data = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: D0)))
    for e in LeaveLedgerEntry.objects.filter(company=company, year=year):
        data[e.employee_id][e.leave_type][e.kind] += e.days
    return data


def _closing(k):
    return sum(k.values(), D0)


def _nav():
    return [('Leave ledger', reverse('led_leave_ledger')), ('Leave ledger report', reverse('rep_leave_ledger')), ('Pay head detail report', reverse('rep_pay_head_detail'))]


def _page(request, title, subtitle, **ctx):
    base = {'title': title, 'subtitle': subtitle, 'nav': _nav(), 'forms': [], 'tables': [], 'downloads': [], 'alerts': []}
    base.update(ctx)
    return render(request, 'statutory2/page.html', base)


def _year(request):
    try:
        y = int(request.GET.get('year') or request.POST.get('year') or timezone.localdate().year)
    except ValueError:
        y = timezone.localdate().year
    return y if 2000 <= y <= 2100 else timezone.localdate().year


@company_owner_required
def leave_ledger(request):
    company = request.user.company
    year = _year(request)
    emps = Employee.objects.filter(company=company).order_by('employee_code')
    types, _p, _e = _leave_types(company)
    if request.method == 'POST':
        act = request.POST.get('act')
        if act == 'rebuild':
            n = rebuild_company(company, year)
            log_action(request, 'UPDATE', None, details=f'Leave ledger rebuilt for {year} ({n} employees)')
            messages.success(request, f'Leave ledger of {year} refreshed for {n} employees. Opening balances and adjustments you typed were kept.')
        elif act == 'manual':
            emp = emps.filter(pk=request.POST.get('employee') or 0).first()
            kind, lt = request.POST.get('kind'), request.POST.get('leave_type')
            try:
                days = q1(Decimal((request.POST.get('days') or '').replace(',', '').strip()))
            except InvalidOperation:
                days = None
            day = None
            try:
                day = datetime.date.fromisoformat(request.POST.get('date') or '')
            except ValueError:
                pass
            if not emp or kind not in ('OPENING', 'ADJUST') or lt not in types or days is None or days == 0 or abs(days) > 366 or not day or day.year != year or (kind == 'OPENING' and days < 0):
                messages.error(request, f'Choose the employee and leave type, enter days (not zero) and a date inside {year}.')
            else:
                LeaveLedgerEntry.objects.create(company=company, employee=emp, leave_type=lt, year=year, entry_date=day, kind=kind, days=days,
                                                note=(request.POST.get('note') or '')[:255], created_by=request.user)
                log_action(request, 'CREATE', emp, details=f'Leave {kind.lower()} {days} {lt} for {emp.employee_code} ({year})')
                messages.success(request, 'Saved.')
        elif act == 'delete':
            LeaveLedgerEntry.objects.filter(pk=request.POST.get('id') or 0, company=company, kind__in=('OPENING', 'ADJUST')).delete()
            messages.success(request, 'Entry removed.')
        return redirect(f'{request.path}?year={year}&employee={request.POST.get("employee_view", "")}')
    if not LeaveLedgerEntry.objects.filter(company=company, year=year).exists() and emps.exists():
        rebuild_company(company, year)                 # first visit for this year: build it
    chosen = emps.filter(pk=request.GET.get('employee') or 0).first()
    data = balances(company, year)
    codes = {e.pk: e for e in emps}
    rows = []
    for eid, per in data.items():
        e = codes.get(eid)
        if e is None:
            continue
        for lt in types:
            k = per.get(lt)
            if not k:
                continue
            rows.append([e.employee_code, e.full_name, LABELS.get(lt, lt), k['OPENING'], k['CREDIT'], k['CARRY'], -k['USED'], -k['ENCASH'], k['ADJUST'], _closing(k),
                         {'href': f'?year={year}&employee={e.pk}', 'label': 'Transactions'}])
    rows.sort(key=lambda r: (r[0], r[2]))
    tables = [{'title': f'Leave balance - {year}', 'note': 'Balance = opening + credit + carried forward - taken - encashed + adjustments.',
               'headers': ['Code', 'Employee', 'Leave type', 'Opening', 'Credit', 'Carried fwd', 'Taken', 'Encashed', 'Adjusted', 'Balance', ''], 'rows': rows}]
    if chosen:
        tx = [[x.entry_date.strftime('%d %b %Y'), LABELS.get(x.leave_type, x.leave_type), x.get_kind_display(), x.days, x.note,
               ({'post': {'act': 'delete', 'id': x.pk, 'year': year, 'employee_view': chosen.pk}, 'label': 'Remove'} if x.kind in ('OPENING', 'ADJUST') else '')]
              for x in LeaveLedgerEntry.objects.filter(employee=chosen, year=year)]
        tables.append({'title': f'Transactions - {chosen.employee_code} {chosen.full_name}', 'headers': ['Date', 'Leave type', 'Entry', 'Days', 'Note', ''], 'rows': tx})
    forms = [
        {'title': 'Year', 'method': 'get', 'button': 'Show', 'fields': [{'label': 'Year', 'name': 'year', 'type': 'number', 'value': year}]},
        {'title': 'Opening balance or adjustment', 'button': 'Save', 'hidden': {'act': 'manual', 'year': year}, 'fields': [
            {'label': 'Employee', 'name': 'employee', 'options': [(e.pk, f'{e.employee_code} - {e.full_name}') for e in emps]},
            {'label': 'Leave type', 'name': 'leave_type', 'options': [(k, LABELS.get(k, k)) for k in types]},
            {'label': 'Entry', 'name': 'kind', 'options': [('OPENING', 'Opening balance'), ('ADJUST', 'Adjustment (+ or -)')]},
            {'label': 'Days', 'name': 'days', 'type': 'number'}, {'label': 'Date', 'name': 'date', 'type': 'date', 'value': f'{year}-01-01'}, {'label': 'Note', 'name': 'note'}]},
        {'title': 'Refresh from leave rules', 'button': 'Rebuild ledger', 'hidden': {'act': 'rebuild', 'year': year}, 'fields': []}]
    return _page(request, 'Leave ledger', 'Every leave credit, leave taken, encashment and carry-forward, with the balance of each employee.', forms=forms, tables=tables)


# ------------------------------------------------------------------ payroll detail rows
EARN_FIELDS = (('basic', 'Basic', 10), ('hra', 'HRA', 11), ('conveyance', 'Conveyance', 12), ('special_allowance', 'Special allowance', 13))
EARN_EXTRA = (('arrears', 'Arrears', 30), ('reimbursements', 'Reimbursements', 31))
DED_FIELDS = (('pf', 'PF', 10), ('esi', 'ESI', 11), ('tds', 'TDS', 12), ('professional_tax', 'Professional tax', 13), ('loan_deduction', 'Loan', 14),
              ('advance_deduction', 'Salary advance', 15), ('insurance_deduction', 'Insurance', 16), ('other_deductions', 'Other deductions', 17))


def detail_rows(line, variable=()):
    """[(kind, code, label, amount, sort)] that add up exactly to the totals of the payroll line.
    `variable` is [(label, amount)] of the variable pay paid in this run, shown as their own heads."""
    def v(name):
        return Decimal(getattr(line, name) or 0)
    rows = [('E', f.upper(), label, v(f), s) for f, label, s in EARN_FIELDS if v(f)]
    if v('lop_amount'):
        rows.append(('E', 'LOP', 'Loss of pay', -v('lop_amount'), 20))
    rows += [('E', f.upper(), label, v(f), s) for f, label, s in EARN_EXTRA if v(f)]
    other = v('other_earnings')
    for label, amount in variable:
        if amount and other:
            take = min(Decimal(amount), other)
            rows.append(('E', 'VARIABLE', label, take, 40))
            other -= take
    if other:
        rows.append(('E', 'OTHER_EARN', 'Other earnings', other, 49))
    gap = v('total_earnings') - sum((r[3] for r in rows), Decimal(0))
    if gap:
        rows.append(('E', 'ADJUST', 'Other adjustment (part-month, joining or exit)', gap, 60))
    ded = [('D', f.upper(), label, v(f), s) for f, label, s in DED_FIELDS if v(f)]
    gap = v('total_deductions') - sum((r[3] for r in ded), Decimal(0))
    if gap:
        ded.append(('D', 'ADJUST', 'Other adjustment', gap, 60))
    return rows + ded


@transaction.atomic
def write_details(line):
    from .models_advanced import VariablePay
    variable = [(vp.get_kind_display(), vp.amount) for vp in VariablePay.objects.filter(employee_id=line.employee_id, paid_in_run_id=line.payroll_run_id)]
    from .models_overtime import OvertimeClaim
    variable += [('Overtime allowance', c.amount) for c in OvertimeClaim.objects.filter(employee_id=line.employee_id, paid_in_run_id=line.payroll_run_id)]
    PayrollDetail.objects.filter(line=line).delete()
    PayrollDetail.objects.bulk_create([PayrollDetail(line=line, kind=k, code=c, label=lab, amount=a, sort=s) for k, c, lab, a, s in detail_rows(line, variable)])


@receiver(post_save, sender=PayrollRunLine)
def _line_saved(sender, instance, created, update_fields=None, **kwargs):
    amount_fields = {f for f, _l, _s in EARN_FIELDS + EARN_EXTRA + DED_FIELDS} | {'total_earnings', 'total_deductions', 'lop_amount', 'other_earnings'}
    if update_fields is not None and not (set(update_fields) & amount_fields):
        return                                           # a payment-status save does not change any amount
    try:
        write_details(instance)
    except Exception:
        pass


def register_reports():
    from .reports import REPORTS, report, T, M, I, totals_of, _d
    if 'leave-ledger' in REPORTS:
        return

    @report('leave-ledger', 'Leave Ledger Report', 'rep_leave_ledger', 'Leave balance of every employee this year: opening, credit, carried forward, taken, encashed and the balance.', needs=())
    def r_leave_ledger(c):
        year = timezone.localdate().year
        types, _p, _e = _leave_types(c['company'])
        if not LeaveLedgerEntry.objects.filter(company=c['company'], year=year).exists():
            rebuild_company(c['company'], year)
        cols = [('code', 'Code', T), ('name', 'Employee', T), ('type', 'Leave type', T), ('opening', 'Opening', M), ('credit', 'Credit', M), ('carry', 'Carried forward', M),
                ('used', 'Taken', M), ('enc', 'Encashed', M), ('adj', 'Adjusted', M), ('bal', 'Balance', M)]
        data = balances(c['company'], year)
        rows = []
        for e in Employee.objects.filter(company=c['company']).order_by('employee_code'):
            for lt in types:
                k = data.get(e.pk, {}).get(lt)
                if k:
                    rows.append({'code': e.employee_code, 'name': e.full_name, 'type': LABELS.get(lt, lt), 'opening': k['OPENING'], 'credit': k['CREDIT'], 'carry': k['CARRY'],
                                 'used': -k['USED'], 'enc': -k['ENCASH'], 'adj': k['ADJUST'], 'bal': _closing(k)})
        return cols, rows, {}, [f'Year {year}. All figures are days.']

    @report('pay-head-detail', 'Pay Head Detail Report', 'rep_pay_head_detail',
            'One row for each pay head of each employee in the month (earnings and deductions). Any new pay head appears here without a change to the report.')
    def r_pay_head_detail(c):
        cols = [('code', 'Code', T), ('name', 'Employee', T), ('kind', 'Type', T), ('head', 'Pay head', T), ('amount', 'Amount', M)]
        run = c['run']
        if run is None:
            return cols, [], {}, []
        lines = PayrollRunLine.objects.filter(payroll_run=run, employee__company=c['company'])
        for l in lines.filter(details__isnull=True).distinct():     # lines saved before detail rows existed
            write_details(l)
        qs = PayrollDetail.objects.filter(line__in=lines).select_related('line__employee').order_by('line__employee__employee_code', 'kind', 'sort')
        rows = [{'code': d.line.employee.employee_code, 'name': d.line.employee.full_name, 'kind': d.get_kind_display(), 'head': d.label, 'amount': d.amount} for d in qs]
        heads = defaultdict(lambda: D0)
        for d in rows:
            heads[(d['kind'], d['head'])] += d['amount']
        note = 'Totals by head: ' + '; '.join(f'{h} {a:,.2f}' for (k, h), a in sorted(heads.items()))
        return cols, rows, {}, [note] if heads else []


urlpatterns = [path('hr/leave-ledger/', leave_ledger, name='led_leave_ledger')]
