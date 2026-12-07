"""Employee self-service (module 8): My Salary, My Tax, My Profile details, My Bank Details (change requests), My Requests
(payroll queries), the one-page hub, and the HR inboxes that answer the requests."""
import datetime
import re
from decimal import Decimal

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils import timezone

from .audit import log_action
from .employee_portal import _employee_only, _mask, _my_employee, _my_payslips, _notify, _owner_only
from .models import Employee, InvestmentDeclaration, SalaryStructure
from .models_ess import BankChangeRequest, PayrollQuery
from .payslip_extras import _month_start

D0 = Decimal('0.00')
IFSC = re.compile(r'^[A-Z]{4}0[A-Z0-9]{6}$')


def _q(v):
    return Decimal(v).quantize(Decimal('0.01'))


def _nav_employee():
    return [('My Profile', reverse('ess_profile')), ('My Salary', reverse('ess_salary')), ('My Payslips', reverse('payslips')), ('My Tax', reverse('ess_tax')),
            ('My Attendance', reverse('attendance')), ('My Leave', reverse('leave_management')), ('My Bank Details', reverse('ess_bank')),
            ('My Documents', reverse('employee_home') + '#documents'), ('My Requests', reverse('ess_queries'))]


def _page(request, title, subtitle, nav=None, **ctx):
    base = {'title': title, 'subtitle': subtitle, 'nav': nav if nav is not None else _nav_employee(), 'forms': [], 'tables': [], 'downloads': [], 'alerts': []}
    base.update(ctx)
    return render(request, 'statutory2/page.html', base)


def _emp_or_none(request):
    emp = _my_employee(request)
    if emp is None:
        messages.error(request, 'No employee record is linked to this login. Please ask HR.')
    return emp


def _fy_start(day):
    return datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def _published_lines(emp):
    return _my_payslips(emp)


# ------------------------------------------------------------------ pages
@_employee_only
def hub(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    bank = BankChangeRequest.objects.filter(employee=emp, status='PENDING').count()
    open_q = PayrollQuery.objects.filter(employee=emp, status__in=('OPEN', 'ANSWERED')).count()
    latest = _published_lines(emp).first()
    rows = [['Latest payslip', f'{latest.payroll_run.month}: net Rs {latest.net_pay}' if latest else 'None published yet'],
            ['Bank change request', 'Waiting for HR' if bank else 'None pending'], ['Payroll queries not closed', open_q]]
    return _page(request, 'My Self Service', f'Hello {emp.first_name}. Everything about your pay and records in one place.',
                 tables=[{'title': 'At a glance', 'headers': ['', ''], 'rows': rows}])


@_employee_only
def profile(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    try:
        prof = emp.statutory_profile
    except Exception:
        prof = None
    rows = [['Employee ID', emp.employee_code], ['Name', emp.full_name], ['Department', emp.department], ['Designation', emp.designation],
            ['Date of joining', f'{emp.date_of_joining:%d %b %Y}'], ['Date of birth', f'{emp.date_of_birth:%d %b %Y}' if emp.date_of_birth else '-'],
            ['Email', emp.email], ['Phone', emp.phone or '-'], ['PAN', _mask(emp.pan_number, 3) or '-'], ['Aadhaar', _mask(emp.aadhar_number, 4) or '-'],
            ['UAN', (prof.uan if prof and prof.uan else '-')], ['ESI IP number', (prof.esi_ip if prof and prof.esi_ip else '-')],
            ['Employment status', emp.get_employment_status_display()]]
    return _page(request, 'My Profile', 'Your personal and employment details. To correct anything, raise a request under My Requests. Your photo is changed on the Profile page.',
                 tables=[{'title': 'Personal information', 'headers': ['Detail', 'Value'], 'rows': rows}],
                 downloads=[{'label': 'Change my photo', 'url': reverse('my_profile')}])


@_employee_only
def salary(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    s = SalaryStructure.objects.filter(employee=emp).first()
    if s is None:
        return _page(request, 'My Salary', 'Your salary structure has not been set up yet. Please ask HR.')
    from .salary_calc import employee_deduction_estimate
    today = timezone.localdate()
    first = today.replace(day=1)
    last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
    est = employee_deduction_estimate(emp.company, s.gross_salary, s.basic, (first, last))
    comp = [['Basic', s.basic], ['House rent allowance', s.hra], ['Conveyance', s.conveyance], ['Special allowance', s.special_allowance]]
    rows = [[n, v, _q(v * 12)] for n, v in comp] + [['Gross salary', s.gross_salary, _q(s.gross_salary * 12)]]
    ded = [['Provident fund', est['pf']], ['ESI', est['esi']], ['Professional tax', est['pt']], ['Income tax (TDS)', est['tds']], ['Total', est['total']]]
    return _page(request, 'My Salary', f'Your salary structure' + (f', effective from {s.effective_from:%d %b %Y}' if s.effective_from else '') + '. Amounts are for a full month.',
                 tables=[{'title': 'Salary structure', 'headers': ['Component', 'Per month (Rs)', 'Per year (Rs)'], 'rows': rows},
                         {'title': 'Estimated monthly deductions', 'headers': ['Deduction', 'Rs per month'], 'rows': ded,
                          'note': 'An estimate for a full month without leave-without-pay or loans. Your payslip has the exact figures.'},
                         {'title': 'Take-home estimate', 'headers': ['', 'Rs per month'], 'rows': [['Gross salary less the deductions above', _q(s.gross_salary - est['total'])]]}])


@_employee_only
def tax(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    from .payroll_engine import annual_tax, tax_year_for_period
    today = timezone.localdate()
    start = _fy_start(today)
    year = f'{start.year}-{(start.year + 1) % 100:02d}'
    used = tax_year_for_period((start, datetime.date(start.year + 1, 3, 31)))
    lines = []
    for l in _published_lines(emp):
        m = _month_start(l.payroll_run.month)
        if m and start <= m <= today:
            lines.append((m, l))
    lines.sort(key=lambda x: x[0])
    gross = sum((l.gross_salary for _, l in lines), D0)
    tds = sum((l.tds for _, l in lines), D0)
    pf = sum((l.pf for _, l in lines), D0)
    pt = sum((l.professional_tax for _, l in lines), D0)
    s = SalaryStructure.objects.filter(employee=emp).first()
    left = max(12 - len(lines), 0)
    projected = gross + (s.gross_salary * left if s else D0)
    annual = annual_tax(projected, used)
    per_month = _q(max(annual - tds, D0) / left) if left else D0
    decl = InvestmentDeclaration.objects.filter(employee=emp).order_by('-created_at')
    return _page(request, 'My Tax', f'Tax year {year}. Tax is deducted every month with your salary (TDS) from the published payslips.',
                 tables=[{'title': 'Tax deducted each month', 'headers': ['Month', 'Gross', 'TDS', 'PF', 'Professional tax'],
                          'rows': [[f'{m:%B %Y}', l.gross_salary, l.tds, l.pf, l.professional_tax] for m, l in lines] + ([['Total', gross, tds, pf, pt]] if lines else [])},
                         {'title': 'Projection for the year', 'headers': ['', 'Rs'],
                          'rows': [['Expected income for the year', _q(projected)], [f'Tax for the year (rules of {used}, new regime)', annual], ['TDS deducted so far', tds],
                                   ['Expected TDS per remaining month', per_month]],
                          'note': 'An estimate from your salary structure. Declarations below are kept on record with proofs; this payroll deducts tax under the new regime.'},
                         {'title': 'My investment declarations', 'headers': ['Year', 'Section', 'Type', 'Declared (Rs)', 'Proof checked'],
                          'rows': [[d.financial_year, d.get_section_display(), d.investment_type, d.declared_amount, 'Yes' if d.is_verified else 'No'] for d in decl]}],
                 downloads=[{'label': 'Add or change a declaration', 'url': reverse('investment_declaration')}, {'label': 'Form 16 and tax documents', 'url': reverse('employee_home') + '#documents'}])


@_employee_only
def bank(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    if request.method == 'POST':
        f = {k: (request.POST.get(k) or '').strip() for k in ('bank_name', 'account_holder_name', 'bank_account_no', 'ifsc_code', 'bank_branch', 'account_type', 'reason')}
        f['ifsc_code'] = f['ifsc_code'].upper()
        acct = f['bank_account_no'].replace(' ', '')
        if not (f['bank_name'] and f['account_holder_name']):
            messages.error(request, 'Enter the bank name and the account holder name.')
        elif not (acct.isdigit() and 9 <= len(acct) <= 18):
            messages.error(request, 'The account number must be 9 to 18 digits.')
        elif not IFSC.match(f['ifsc_code']):
            messages.error(request, 'The IFSC code looks wrong. It is 4 letters, a zero, then 6 letters or digits.')
        elif BankChangeRequest.objects.filter(employee=emp, status='PENDING').exists():
            messages.error(request, 'You already have a bank change request waiting for HR.')
        else:
            f['bank_account_no'] = acct
            f['account_type'] = f['account_type'] if f['account_type'] in ('SAVINGS', 'CURRENT', 'SALARY') else ''
            req = BankChangeRequest.objects.create(employee=emp, company=emp.company, **f)
            log_action(request, 'CREATE', req, company=emp.company, details='Bank change requested')
            for owner in emp.company.users.filter(role='COMPANY_OWNER') if hasattr(emp.company, 'users') else []:
                _notify(owner, f'{emp.full_name} asked to change bank details')
            messages.success(request, 'Sent to HR. Your bank details change only after HR approves, so the next salary may still go to the old account.')
        return redirect('ess_bank')
    reqs = BankChangeRequest.objects.filter(employee=emp)
    form = {'title': 'Request a bank change', 'button': 'Send to HR', 'fields': [
        {'name': 'bank_name', 'label': 'Bank name'}, {'name': 'account_holder_name', 'label': 'Name on the account', 'value': emp.full_name},
        {'name': 'bank_account_no', 'label': 'Account number'}, {'name': 'ifsc_code', 'label': 'IFSC code'}, {'name': 'bank_branch', 'label': 'Branch'},
        {'name': 'account_type', 'label': 'Account type', 'options': [('SAVINGS', 'Savings'), ('SALARY', 'Salary'), ('CURRENT', 'Current')]},
        {'name': 'reason', 'label': 'Reason'}]}
    cur = [['Bank', emp.bank_name or '-'], ['Account number', _mask(emp.bank_account_no, 4) or '-'], ['IFSC', emp.ifsc_code or '-'], ['Branch', emp.bank_branch or '-'],
           ['Status', emp.get_bank_status_display()]]
    return _page(request, 'My Bank Details', 'Your salary account. You cannot edit it directly: send a change request and HR approves it.', forms=[form],
                 tables=[{'title': 'Current bank details', 'headers': ['', ''], 'rows': cur},
                         {'title': 'My change requests', 'headers': ['Sent', 'New bank', 'Account', 'Status', 'HR comment'],
                          'rows': [[f'{r.created_at:%d %b %Y}', r.bank_name, _mask(r.bank_account_no, 4), r.get_status_display(), r.comment] for r in reqs]}])


@_employee_only
def queries(request):
    emp = _emp_or_none(request)
    if emp is None:
        return redirect('employee_home')
    if request.method == 'POST':
        subject, message = (request.POST.get('subject') or '').strip()[:150], (request.POST.get('message') or '').strip()
        cat = request.POST.get('category')
        if request.POST.get('act') == 'close':
            qy = PayrollQuery.objects.filter(employee=emp, pk=request.POST.get('pk') or 0).first()
            if qy:
                qy.status = 'CLOSED'
                qy.save(update_fields=['status'])
            return redirect('ess_queries')
        if not subject or not message or cat not in dict(PayrollQuery.CATEGORY_CHOICES):
            messages.error(request, 'Choose a topic and write the subject and your question.')
        else:
            qy = PayrollQuery.objects.create(employee=emp, company=emp.company, category=cat, subject=subject, message=message[:3000])
            log_action(request, 'CREATE', qy, company=emp.company, details='Payroll query raised')
            for owner in emp.company.users.filter(role='COMPANY_OWNER') if hasattr(emp.company, 'users') else []:
                _notify(owner, f'{emp.full_name} raised a payroll query: {subject}')
            messages.success(request, 'Sent to HR. You will see the answer here.')
        return redirect('ess_queries')
    mine = PayrollQuery.objects.filter(employee=emp)
    form = {'title': 'Ask HR or payroll', 'button': 'Send', 'fields': [
        {'name': 'category', 'label': 'About', 'options': PayrollQuery.CATEGORY_CHOICES}, {'name': 'subject', 'label': 'Subject'},
        {'name': 'message', 'label': 'Your question', 'type': 'textarea'}]}
    rows = [[f'{r.created_at:%d %b %Y}', r.get_category_display(), r.subject, r.message, r.get_status_display(), r.reply or '-',
             {'post': {'act': 'close', 'pk': r.pk}, 'label': 'Close'} if r.status == 'ANSWERED' else ''] for r in mine]
    return _page(request, 'My Requests', 'Ask a question about your salary, payslip, tax or deductions. HR answers here. Leave and attendance requests are under My Leave and My Attendance.',
                 forms=[form], tables=[{'title': 'My questions', 'headers': ['Date', 'About', 'Subject', 'Question', 'Status', 'Answer', ''], 'rows': rows}],
                 downloads=[{'label': 'Attendance regularisation requests', 'url': reverse('my_requests')}])


# ------------------------------------------------------------------ HR inboxes
def _owner_nav():
    return [('Bank change requests', reverse('hr_bank_requests')), ('Payroll queries', reverse('hr_payroll_queries'))]


@_owner_only
def hr_bank_requests(request):
    co = request.user.company
    if request.method == 'POST':
        req = BankChangeRequest.objects.filter(company=co, pk=request.POST.get('pk') or 0, status='PENDING').first()
        act = request.POST.get('act')
        if req and act in ('approve', 'reject'):
            req.status = 'APPROVED' if act == 'approve' else 'REJECTED'
            req.decided_by, req.decided_at = request.user, timezone.now()
            req.comment = (request.POST.get('comment') or '')[:255]
            req.save()
            if act == 'approve':
                Employee.objects.filter(pk=req.employee_id).update(
                    bank_name=req.bank_name, account_holder_name=req.account_holder_name, bank_account_no=req.bank_account_no, ifsc_code=req.ifsc_code,
                    bank_branch=req.bank_branch, account_type=req.account_type or '', bank_status='VERIFIED')
            log_action(request, 'UPDATE', req, company=co, details=f'Bank change {req.status.lower()} for {req.employee.employee_code}')
            _notify(req.employee.user, f'Your bank change request was {req.status.lower()}.')
            messages.success(request, f'Request {req.status.lower()}.')
        else:
            messages.error(request, 'That request is not waiting any more.')
        return redirect('hr_bank_requests')
    rows = []
    for r in BankChangeRequest.objects.filter(company=co).select_related('employee'):
        old = f'{r.employee.bank_name} {_mask(r.employee.bank_account_no, 4)}'.strip() or '-'
        action = ''
        if r.status == 'PENDING':
            action = {'post': {'act': 'approve', 'pk': r.pk}, 'label': 'Approve'}
        rows.append([f'{r.created_at:%d %b %Y}', f'{r.employee.employee_code} {r.employee.full_name}', old, f'{r.bank_name} {r.bank_account_no} {r.ifsc_code}',
                     r.reason or '-', r.get_status_display(), action, {'post': {'act': 'reject', 'pk': r.pk}, 'label': 'Reject'} if r.status == 'PENDING' else ''])
    return _page(request, 'Bank change requests', 'Check the new account with the employee (a cancelled cheque or passbook) before you approve. Approving updates the employee master.',
                 nav=_owner_nav(), tables=[{'title': 'Requests', 'headers': ['Sent', 'Employee', 'Current account', 'New account', 'Reason', 'Status', '', ''], 'rows': rows}])


@_owner_only
def hr_payroll_queries(request):
    co = request.user.company
    if request.method == 'POST':
        qy = PayrollQuery.objects.filter(company=co, pk=request.POST.get('pk') or 0).first()
        reply = (request.POST.get('reply') or '').strip()
        if qy and reply:
            qy.reply, qy.replied_by, qy.replied_at, qy.status = reply[:3000], request.user, timezone.now(), 'ANSWERED'
            qy.save()
            log_action(request, 'UPDATE', qy, company=co, details=f'Payroll query answered for {qy.employee.employee_code}')
            _notify(qy.employee.user, f'HR answered your query: {qy.subject}')
            messages.success(request, 'Answer sent.')
        else:
            messages.error(request, 'Choose a question and write the answer.')
        return redirect('hr_payroll_queries')
    open_q = list(PayrollQuery.objects.filter(company=co, status='OPEN').select_related('employee'))
    form = {'title': 'Answer a question', 'button': 'Send answer', 'fields': [
        {'name': 'pk', 'label': 'Question', 'options': [(str(q.pk), f'{q.employee.employee_code} - {q.subject}') for q in open_q] or [('', 'No open questions')]},
        {'name': 'reply', 'label': 'Answer', 'type': 'textarea'}]}
    rows = [[f'{r.created_at:%d %b %Y}', f'{r.employee.employee_code} {r.employee.full_name}', r.get_category_display(), r.subject, r.message, r.get_status_display(), r.reply or '-']
            for r in PayrollQuery.objects.filter(company=co).select_related('employee')]
    return _page(request, 'Payroll queries', 'Questions your employees raised from My Requests.', nav=_owner_nav(), forms=[form],
                 tables=[{'title': 'All questions', 'headers': ['Date', 'Employee', 'About', 'Subject', 'Question', 'Status', 'Answer'], 'rows': rows}])


urlpatterns = [
    path('me/ess/', hub, name='ess_hub'),
    path('me/ess/profile/', profile, name='ess_profile'),
    path('me/ess/salary/', salary, name='ess_salary'),
    path('me/ess/tax/', tax, name='ess_tax'),
    path('me/ess/bank/', bank, name='ess_bank'),
    path('me/ess/requests/', queries, name='ess_queries'),
    path('hr/bank-requests/', hr_bank_requests, name='hr_bank_requests'),
    path('hr/payroll-queries/', hr_payroll_queries, name='hr_payroll_queries'),
]
