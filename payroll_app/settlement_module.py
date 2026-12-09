"""Full and final settlement pages: create, calculate, edit lines, approve, record payments, statement PDF, history."""
import datetime
import re
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone

from .audit import log_action
from .models import ArrearsRecord, Employee, PayrollRunLine
from .models_features import Loan
from .models_settlement import FinalSettlement, SettlementItem, SettlementPayment
from .permissions import company_owner_required
from .settlement_calc import D0, month_end, month_start, q, recalculate, update_totals
from .statutory_phase2 import _page, parse_day


def _dec(text):
    try:
        v = Decimal(str(text).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        return None
    return q(v) if v >= 0 else None


def _own(request, pk):
    return get_object_or_404(FinalSettlement.objects.select_related('employee', 'company'), pk=pk, company=request.user.company)


def _nav():
    return [('All settlements', reverse('fnf_list')), ('Old settlement records', reverse('full_final_settlement'))]


def _open_statuses():
    return ('DRAFT', 'APPROVED')


@company_owner_required
def fnf_list(request):
    co = request.user.company
    if request.method == 'POST':
        emp = Employee.objects.filter(company=co, pk=request.POST.get('employee') or 0).first()
        lwd, res = parse_day(request.POST.get('last_working_day')), parse_day(request.POST.get('resignation_date'))
        days = request.POST.get('notice_days_required') or '30'
        if emp is None or lwd is None:
            messages.error(request, 'Choose the employee and the last working day.')
        elif lwd < emp.date_of_joining:
            messages.error(request, 'The last working day is before the joining date.')
        elif FinalSettlement.objects.filter(employee=emp, status__in=_open_statuses()).exists():
            messages.error(request, 'This employee already has a settlement in progress.')
        elif not days.isdigit() or int(days) > 365:
            messages.error(request, 'Notice days must be a number from 0 to 365.')
        else:
            s = FinalSettlement.objects.create(company=co, employee=emp, last_working_day=lwd, resignation_date=res, created_by=request.user,
                                               exit_type=request.POST.get('exit_type') if request.POST.get('exit_type') in dict(FinalSettlement.EXIT_CHOICES) else 'RESIGNED',
                                               notice_days_required=int(days),
                                               notice_mode=request.POST.get('notice_mode') if request.POST.get('notice_mode') in dict(FinalSettlement.NOTICE_CHOICES) else 'RECOVER')
            recalculate(s)
            log_action(request, 'CREATE', s, company=co, details=f'Final settlement started for {emp.employee_code}')
            return redirect('fnf_detail', pk=s.pk)
        return redirect('fnf_list')
    busy = set(FinalSettlement.objects.filter(company=co, status__in=_open_statuses()).values_list('employee_id', flat=True))
    emps = [(str(e.pk), f'{e.employee_code} {e.full_name}') for e in Employee.objects.filter(company=co, employment_status__in=('ACTIVE', 'ON_LEAVE')).order_by('employee_code') if e.pk not in busy]
    form = {'title': 'Start a full and final settlement', 'button': 'Calculate', 'fields': [
        {'name': 'employee', 'label': 'Employee', 'options': emps or [('', 'No active employees')]},
        {'name': 'last_working_day', 'label': 'Last working day', 'type': 'date'}, {'name': 'resignation_date', 'label': 'Resignation / notice date', 'type': 'date'},
        {'name': 'exit_type', 'label': 'Reason for leaving', 'options': FinalSettlement.EXIT_CHOICES},
        {'name': 'notice_days_required', 'label': 'Notice days required', 'type': 'number', 'value': 30},
        {'name': 'notice_mode', 'label': 'If notice is short', 'options': FinalSettlement.NOTICE_CHOICES}]}
    rows = []
    for s in FinalSettlement.objects.filter(company=co).select_related('employee'):
        rows.append([{'href': reverse('fnf_detail', args=[s.pk]), 'label': f'{s.employee.employee_code} {s.employee.full_name}'}, f'{s.last_working_day:%d %b %Y}',
                     s.get_exit_type_display(), s.get_status_display(), s.net_amount, s.paid_total, s.direction])
    return _page(request, 'Full and final settlement', 'Calculate everything due to, or from, an employee who is leaving, approve it, and keep the payment history.',
                 forms=[form], tables=[{'title': 'Settlements', 'headers': ['Employee', 'Last working day', 'Reason', 'Status', 'Net (Rs)', 'Paid / received (Rs)', ''], 'rows': rows}],
                 nav=_nav())


def _approve(request, s):
    from .models import PayrollRun
    emp = s.employee
    s.previous_employee_status = emp.employment_status
    Employee.objects.filter(pk=emp.pk).update(employment_status='TERMINATED' if s.exit_type == 'TERMINATED' else 'RESIGNED')
    ArrearsRecord.objects.filter(employee=emp, paid_in_run__isnull=True, settled_in__isnull=True).update(settled_in=s)
    if s.items.filter(code='E_REIMB', amount__gt=0).exists():           # the claims in the settlement are now paid; payroll must not pay them again
        from .models import Reimbursement
        Reimbursement.objects.filter(employee=emp, status='APPROVED', paid_in_run__isnull=True, settled_in__isnull=True).update(settled_in=s)
    closed = []
    for it in s.items.filter(code__startswith='D_LOAN_'):
        pk = int(it.code.split('_')[-1])
        if Loan.objects.filter(pk=pk, status='ACTIVE').update(status='CLOSED', notes='Recovered in full and final settlement'):
            closed.append(str(pk))
    s.closed_loans = ','.join(closed)
    if s.salary_from:                      # salary now comes from this settlement: draft payroll lines for those months would pay it twice
        for l in PayrollRunLine.objects.filter(employee=emp, payroll_run__status__in=('DRAFT', 'VALIDATED')).select_related('payroll_run'):
            m = month_start(l.payroll_run.month)
            if m and m >= s.salary_from:
                l.delete()
    s.status, s.approved_by, s.approved_at = 'APPROVED', request.user, timezone.now()
    s.save()


def _reopen(request, s, reason):
    Employee.objects.filter(pk=s.employee_id).update(employment_status=s.previous_employee_status or 'ACTIVE')
    ArrearsRecord.objects.filter(settled_in=s).update(settled_in=None)
    from .models import Reimbursement
    Reimbursement.objects.filter(settled_in=s).update(settled_in=None)
    for pk in [x for x in s.closed_loans.split(',') if x]:
        Loan.objects.filter(pk=int(pk), status='CLOSED').update(status='ACTIVE', notes='')
    s.status, s.approved_by, s.approved_at, s.closed_loans, s.reopen_reason = 'DRAFT', None, None, '', reason[:255]
    s.save()


@company_owner_required
def fnf_detail(request, pk):
    s = _own(request, pk)
    co = request.user.company
    if request.method == 'POST':
        act = request.POST.get('act')
        draft = s.status == 'DRAFT'
        if act == 'recalc' and draft:
            recalculate(s)
            messages.success(request, 'Recalculated. Lines you changed by hand were kept.')
        elif act == 'approve' and draft:
            recalculate(s) if request.POST.get('fresh') else update_totals(s)
            _approve(request, s)
            log_action(request, 'UPDATE', s, company=co, details=f'Settlement approved: net Rs {s.net_amount}')
            messages.success(request, 'Approved. The employee is marked as left and will not appear in the next payroll.')
        elif act == 'delete' and draft:
            log_action(request, 'DELETE', s, company=co, details='Draft settlement deleted')
            s.delete()
            messages.success(request, 'Draft deleted.')
            return redirect('fnf_list')
        elif act == 'add' and draft:
            amount, label = _dec(request.POST.get('amount')), (request.POST.get('label') or '').strip()[:120]
            kind = request.POST.get('kind')
            if kind in ('E', 'D') and label and amount is not None:
                SettlementItem.objects.create(settlement=s, kind=kind, code=f'M_{timezone.now().strftime("%H%M%S%f")}', label=label, amount=amount,
                                              note=(request.POST.get('note') or '')[:300], manual=True, sort=90)
                update_totals(s)
                log_action(request, 'UPDATE', s, company=co, details=f'Settlement line added: {label} Rs {amount}')
            else:
                messages.error(request, 'Choose earning or deduction, a name, and an amount.')
        elif act == 'edit' and draft:
            it = s.items.filter(pk=request.POST.get('item') or 0).first()
            amount = _dec(request.POST.get('amount'))
            if it and amount is not None:
                old = it.amount
                it.amount, it.overridden = amount, True
                it.note = ((request.POST.get('note') or '').strip() or it.note)[:300]
                it.save()
                update_totals(s)
                log_action(request, 'UPDATE', s, company=co, details=f'Settlement line changed: {it.label} Rs {old} to Rs {amount}')
            else:
                messages.error(request, 'Choose a line and enter the new amount.')
        elif act == 'remove' and draft:
            it = s.items.filter(pk=request.POST.get('item') or 0, manual=True).first()
            if it:
                it.delete()
                update_totals(s)
        elif act == 'reopen' and s.status == 'APPROVED' and not s.payments.exists():
            reason = (request.POST.get('reason') or '').strip()
            if len(reason) < 5:
                messages.error(request, 'Write the reason for reopening (at least 5 characters).')
            else:
                _reopen(request, s, reason)
                log_action(request, 'UPDATE', s, company=co, details=f'Settlement reopened: {reason[:150]}')
                messages.success(request, 'Reopened as a draft.')
        elif act == 'pay' and s.status in ('APPROVED', 'PAID'):
            amount, day = _dec(request.POST.get('amount')), parse_day(request.POST.get('paid_on'))
            left = s.due_total - s.paid_total
            if not amount or amount <= 0 or day is None:
                messages.error(request, 'Enter the date and the amount.')
            elif amount > left:
                messages.error(request, f'That is more than the balance of Rs {left}.')
            else:
                mode = request.POST.get('mode') if request.POST.get('mode') in dict(SettlementPayment.MODE_CHOICES) else 'BANK'
                SettlementPayment.objects.create(settlement=s, paid_on=day, amount=amount, mode=mode, reference=(request.POST.get('reference') or '')[:60],
                                                 note=(request.POST.get('note') or '')[:200], recorded_by=request.user)
                s.status = 'PAID' if s.paid_total >= s.due_total else 'APPROVED'
                s.save()
                log_action(request, 'UPDATE', s, company=co, details=f'Settlement payment Rs {amount} on {day:%d %b %Y}')
                messages.success(request, 'Payment recorded.')
        else:
            messages.error(request, 'That action is not available now.')
        return redirect('fnf_detail', pk=s.pk) if FinalSettlement.objects.filter(pk=s.pk).exists() else redirect('fnf_list')

    items = list(s.items.all())
    draft = s.status == 'DRAFT'
    rm = lambda i: {'post': {'act': 'remove', 'item': i.pk}, 'label': 'Remove'} if draft and i.manual else ''
    earn = [[i.label, i.amount, i.note + (' (changed by HR)' if i.overridden else ''), rm(i)] for i in items if i.kind == 'E']
    ded = [[i.label, i.amount, i.note + (' (changed by HR)' if i.overridden else ''), rm(i)] for i in items if i.kind == 'D']
    left = s.due_total - s.paid_total
    forms = []
    if draft:
        forms += [
            {'title': 'Actions', 'button': 'Recalculate', 'hidden': {'act': 'recalc'}, 'fields': []},
            {'title': 'Change the amount of a line', 'button': 'Save change', 'hidden': {'act': 'edit'}, 'fields': [
                {'name': 'item', 'label': 'Line', 'options': [(str(i.pk), f'{i.get_kind_display()}: {i.label}') for i in items]}, {'name': 'amount', 'label': 'New amount (Rs)', 'type': 'number'}, {'name': 'note', 'label': 'Reason'}]},
            {'title': 'Add a line (incentive, other recovery, ...)', 'button': 'Add', 'hidden': {'act': 'add'}, 'fields': [
                {'name': 'kind', 'label': 'Type', 'options': [('E', 'Earning'), ('D', 'Deduction / recovery')]}, {'name': 'label', 'label': 'Name'}, {'name': 'amount', 'label': 'Amount (Rs)', 'type': 'number'}, {'name': 'note', 'label': 'Note'}]},
            {'title': 'Approve', 'button': 'Approve settlement', 'hidden': {'act': 'approve'}, 'fields': []},
            {'title': 'Delete this draft', 'button': 'Delete draft', 'hidden': {'act': 'delete'}, 'fields': []}]
    elif s.status == 'APPROVED' and not s.payments.exists():
        forms.append({'title': 'Reopen (owner only, with a reason)', 'button': 'Reopen as draft', 'hidden': {'act': 'reopen'}, 'fields': [{'name': 'reason', 'label': 'Reason'}]})
    if s.status == 'APPROVED' and left > 0:
        forms.append({'title': 'Record a payment' if s.net_amount >= 0 else 'Record money received from the employee', 'button': 'Save payment', 'hidden': {'act': 'pay'}, 'fields': [
            {'name': 'paid_on', 'label': 'Date', 'type': 'date', 'value': timezone.localdate().isoformat()}, {'name': 'amount', 'label': 'Amount (Rs)', 'type': 'number', 'value': str(left)},
            {'name': 'mode', 'label': 'Mode', 'options': SettlementPayment.MODE_CHOICES}, {'name': 'reference', 'label': 'Reference / UTR'}]})
    pays = [[f'{p.paid_on:%d %b %Y}', p.get_mode_display(), p.reference or '-', p.amount, p.note or ''] for p in s.payments.all()]
    summary = [['Total earnings', s.total_earnings], ['Total deductions', s.total_deductions], [f'Net settlement ({s.direction.lower()})', abs(s.net_amount)],
               ['Paid or received so far', s.paid_total], ['Balance', left]]
    emp = s.employee
    sub = (f'{emp.employee_code} {emp.full_name}, {emp.designation}. Joined {emp.date_of_joining:%d %b %Y}, last working day {s.last_working_day:%d %b %Y}. '
           f'Status: {s.get_status_display()}.')
    return _page(request, f'Settlement: {emp.full_name}', sub, nav=_nav(), forms=forms,
                 downloads=[{'label': 'Download settlement statement (PDF)', 'url': reverse('fnf_pdf', args=[s.pk])}],
                 tables=[{'title': 'Earnings', 'headers': ['Component', 'Rs', 'How it was worked out', ''], 'rows': earn},
                         {'title': 'Deductions and recoveries', 'headers': ['Component', 'Rs', 'How it was worked out', ''], 'rows': ded},
                         {'title': 'Summary', 'headers': ['', 'Rs'], 'rows': summary},
                         {'title': 'Payment history', 'headers': ['Date', 'Mode', 'Reference', 'Rs', 'Note'], 'rows': pays}])


def build_settlement_pdf(s):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from .amount_words import rupees_in_words
    from .models import CompanySettings
    emp, co = s.employee, s.company
    cs = CompanySettings.objects.filter(company=co).first()
    name = (cs.company_name if cs and cs.company_name != 'My Company' else None) or co.name
    base = getSampleStyleSheet()['Normal']
    n = ParagraphStyle('n', parent=base, fontName='Helvetica', fontSize=8.5, leading=11)
    b = ParagraphStyle('b', parent=n, fontName='Helvetica-Bold')
    r = ParagraphStyle('r', parent=n, alignment=2)
    h = ParagraphStyle('h', parent=n, fontName='Helvetica-Bold', fontSize=13, leading=16)
    grey = colors.HexColor('#999999')
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm, title=f'Full and final settlement {emp.employee_code}')
    W = A4[0] - 28 * mm
    story = []
    logo = None
    if cs and getattr(cs, 'logo_data', ''):
        try:
            import base64
            from PIL import Image as PI
            raw = base64.b64decode(cs.logo_data)
            iw, ih = PI.open(BytesIO(raw)).size
            sc = min(55 * mm / iw, 15 * mm / ih)
            logo = Image(BytesIO(raw), width=iw * sc, height=ih * sc)
            logo.hAlign = 'LEFT'
        except Exception:
            logo = None
    story.append(Table([[logo or Paragraph(f'<b>{name}</b>', h), Paragraph('FULL AND FINAL SETTLEMENT', ParagraphStyle('t', parent=b, alignment=2, fontSize=11))]], colWidths=[W * .55, W * .45]))
    story += [Spacer(1, 3 * mm), Paragraph(name.upper(), b), Spacer(1, 3 * mm)]
    info = [['Employee ID', emp.employee_code, 'Employee name', emp.full_name], ['Designation', emp.designation, 'Department', emp.department],
            ['Date of joining', f'{emp.date_of_joining:%d-%m-%Y}', 'Last working day', f'{s.last_working_day:%d-%m-%Y}'],
            ['Reason for leaving', s.get_exit_type_display(), 'Notice', f'{s.notice_days_required} days' + (f', given {s.resignation_date:%d-%m-%Y}' if s.resignation_date else '')],
            ['PAN', emp.pan_number or '-', 'Status', s.get_status_display()]]
    t = Table([[Paragraph(str(c), b if i % 2 == 0 else n) for i, c in enumerate(row)] for row in info], colWidths=[W * .2, W * .3, W * .2, W * .3])
    t.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), .6, grey), ('LINEBELOW', (0, -1), (-1, -1), .6, grey), ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 4 * mm)]

    def block(title, kind):
        rows = [[Paragraph(f'<b>{title}</b>', n), Paragraph('<b>Amount (Rs)</b>', r), Paragraph('<b>Basis</b>', n)]]
        for i in s.items.filter(kind=kind):
            rows.append([Paragraph(i.label, n), Paragraph(f'{i.amount:,.2f}', r), Paragraph(i.note or '', ParagraphStyle('s', parent=n, fontSize=7, leading=9, textColor=colors.HexColor('#555555')))])
        rows.append([Paragraph('<b>Total</b>', n), Paragraph(f'<b>{(s.total_earnings if kind == "E" else s.total_deductions):,.2f}</b>', r), ''])
        tt = Table(rows, colWidths=[W * .34, W * .16, W * .5])
        tt.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), .6, grey), ('LINEBELOW', (0, 0), (-1, 0), .6, grey), ('LINEABOVE', (0, -1), (-1, -1), .6, grey), ('LINEBELOW', (0, -1), (-1, -1), .6, grey),
                                ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
        return tt
    story += [block('Earnings', 'E'), Spacer(1, 3 * mm), block('Deductions and recoveries', 'D'), Spacer(1, 4 * mm)]
    words = rupees_in_words(abs(s.net_amount))
    story += [Paragraph(f'<b>NET SETTLEMENT: Rs {abs(s.net_amount):,.2f}</b> ({s.direction.lower()})', ParagraphStyle('net', parent=b, fontSize=10, textColor=colors.HexColor('#1f4e9c'), alignment=2)),
              Paragraph(f'In words: {words}', n), Spacer(1, 4 * mm)]
    pays = list(s.payments.all())
    if pays:
        rows = [[Paragraph('<b>Date</b>', n), Paragraph('<b>Mode</b>', n), Paragraph('<b>Reference</b>', n), Paragraph('<b>Amount (Rs)</b>', r)]] + \
               [[Paragraph(f'{p.paid_on:%d-%m-%Y}', n), Paragraph(p.get_mode_display(), n), Paragraph(p.reference or '-', n), Paragraph(f'{p.amount:,.2f}', r)] for p in pays]
        rows.append([Paragraph('<b>Total</b>', n), '', '', Paragraph(f'<b>{s.paid_total:,.2f}</b>', r)])
        pt = Table(rows, colWidths=[W * .2, W * .2, W * .35, W * .25])
        pt.setStyle(TableStyle([('LINEABOVE', (0, 0), (-1, 0), .6, grey), ('LINEBELOW', (0, 0), (-1, 0), .6, grey), ('LINEBELOW', (0, -1), (-1, -1), .6, grey)]))
        story += [Paragraph('<b>Payment history</b>', n), pt, Spacer(1, 4 * mm)]
    sign = Table([[Paragraph('<b>Employee signature</b>', ParagraphStyle('c', parent=n, alignment=1)), Paragraph('<b>Authorised signatory</b>', ParagraphStyle('c2', parent=n, alignment=1))]],
                 colWidths=[W * .5, W * .5], rowHeights=[22 * mm])
    sign.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'BOTTOM'), ('LINEABOVE', (0, 0), (-1, 0), .6, grey)]))
    story += [sign, Spacer(1, 3 * mm), Paragraph('I acknowledge the above as full and final settlement of all my dues. This is a computer generated statement.',
                                                 ParagraphStyle('f', parent=n, fontSize=7.5, textColor=colors.HexColor('#c00000'), alignment=1))]
    doc.build(story)
    return buf.getvalue()


@company_owner_required
def fnf_pdf(request, pk):
    s = _own(request, pk)
    log_action(request, 'OTHER', s, company=s.company, details='Settlement statement downloaded')
    resp = HttpResponse(build_settlement_pdf(s), content_type='application/pdf')
    resp['Content-Disposition'] = 'attachment; filename="%s"' % re.sub(r'[^A-Za-z0-9._-]+', '_', f'FnF_{s.employee.employee_code}_{s.last_working_day:%Y%m%d}.pdf')
    return resp


urlpatterns = [
    path('hr/settlements/', fnf_list, name='fnf_list'),
    path('hr/settlements/<int:pk>/', fnf_detail, name='fnf_detail'),
    path('hr/settlements/<int:pk>/pdf/', fnf_pdf, name='fnf_pdf'),
]
