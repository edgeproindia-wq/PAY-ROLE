"""Phase-3 pages: leave cancellation, grievances, announcements, loans, insurance,
professional-tax slabs, investment-proof downloads and the admin demo-request CRM.
Every view is role-checked by decorator AND scoped by company/employee in its query,
so changing an id in the URL never reaches another company's or employee's data."""
import datetime
import os

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .audit import log_action
from .models import DemoRequest, Employee, InvestmentDeclaration, LeaveRequest, Notification, User
from .models_features import (Announcement, DemoRequestActivity, Grievance, GrievanceUpdate, InsurancePolicy,
                              Loan, ProfessionalTaxSlab)
from .permissions import (admin_required, company_owner_required, effective_role, get_object_scoped,
                          owner_or_employee_required)

TEXT = 'form-control'


def _style(form):
    for f in form.fields.values():
        f.widget.attrs.setdefault('class', TEXT)
    return form


def _employee(request):
    return getattr(request.user, 'employee_profile', None) if effective_role(request.user) == 'EMPLOYEE' else None


def _owners(company):
    return User.objects.filter(company=company, role='COMPANY_OWNER', is_active=True)


def _notify(users, message, link=''):
    for u in users:
        if u is not None:
            Notification.objects.create(recipient=u, message=message[:255], link=link)


def _file(fieldfile):
    if not fieldfile:
        raise Http404
    name = os.path.basename(fieldfile.name)
    try:
        handle = fieldfile.open('rb')
    except Exception:           # missing from storage (lost / not uploaded): never a 500
        raise Http404('This file is no longer available. Please upload it again.')
    return FileResponse(handle, as_attachment=True, filename=name)


# ================================================================ leave cancellation
@require_POST
@owner_or_employee_required
def leave_cancel(request, pk):
    emp = _employee(request)
    if emp is None:
        raise PermissionDenied('Only the employee can cancel their own leave.')
    leave = get_object_or_404(LeaveRequest, pk=pk, employee=emp)
    today = timezone.localdate()
    if leave.status == 'PENDING' or (leave.status == 'APPROVED' and leave.from_date > today):
        leave.status = 'CANCELLED'
        leave.cancelled_at = timezone.now()
        leave.cancellation_reason = (request.POST.get('reason') or '').strip()[:255]
        leave.save()
        log_action(request, 'UPDATE', leave, details='Leave cancelled by employee')
        _notify(_owners(emp.company), f'{emp} cancelled a {leave.get_leave_type_display()} request '
                                      f'({leave.from_date:%d %b} - {leave.to_date:%d %b}).', '/leave_management/')
        messages.success(request, 'Leave request cancelled.')
    else:
        messages.error(request, 'Only pending leave, or approved leave that has not started, can be cancelled.')
    return redirect(request.POST.get('next') or 'employee_home')


# ================================================================ grievances
class GrievanceForm(forms.ModelForm):
    class Meta:
        model = Grievance
        fields = ['category', 'subject', 'department', 'description', 'attachment']
        widgets = {'description': forms.Textarea(attrs={'rows': 4})}


class GrievanceUpdateForm(forms.Form):
    message = forms.CharField(widget=forms.Textarea(attrs={'rows': 3}), max_length=2000, required=False, label='Comment / response')
    status = forms.ChoiceField(choices=[('', '-- keep current --')] + Grievance.STATUS_CHOICES, required=False)
    assigned_to = forms.ModelChoiceField(queryset=User.objects.none(), required=False, label='Assign to')


def _grievance_for(request, pk):
    role = effective_role(request.user)
    if role == 'EMPLOYEE':
        emp = _employee(request)
        return get_object_or_404(Grievance, pk=pk, employee=emp) if emp else None
    if role == 'COMPANY_OWNER':
        return get_object_or_404(Grievance, pk=pk, company=request.user.company)
    raise PermissionDenied


@owner_or_employee_required
def grievances(request):
    role = effective_role(request.user)
    if role == 'EMPLOYEE':
        emp = _employee(request)
        if emp is None:
            raise PermissionDenied('No employee profile linked to this account.')
        form = _style(GrievanceForm(request.POST or None, request.FILES or None))
        if request.method == 'POST' and form.is_valid():
            g = form.save(commit=False)
            g.employee, g.company = emp, emp.company
            g.save()
            GrievanceUpdate.objects.create(grievance=g, author=request.user, new_status='OPEN', message='Grievance raised')
            log_action(request, 'CREATE', g, details=f'Grievance {g.tracking_id} raised')
            _notify(_owners(emp.company), f'New grievance {g.tracking_id}: {g.subject}', f'/grievances/{g.pk}/')
            messages.success(request, f'Grievance submitted. Your tracking ID is {g.tracking_id}.')
            return redirect('grievance_detail', pk=g.pk)
        items = Grievance.objects.filter(employee=emp)
        return render(request, 'features/grievances.html', {'form': form, 'items': items, 'is_owner': False})
    items = Grievance.objects.filter(company=request.user.company).select_related('employee', 'assigned_to')
    status = request.GET.get('status', '')
    if status:
        items = items.filter(status=status)
    return render(request, 'features/grievances.html', {'items': items, 'is_owner': True, 'status': status,
                                                        'statuses': Grievance.STATUS_CHOICES})


@owner_or_employee_required
def grievance_detail(request, pk):
    g = _grievance_for(request, pk)
    if g is None:
        raise Http404
    is_owner = effective_role(request.user) == 'COMPANY_OWNER'
    form = GrievanceUpdateForm(request.POST or None)
    form.fields['assigned_to'].queryset = User.objects.filter(company=g.company, role='COMPANY_OWNER')
    if not is_owner:
        del form.fields['status'], form.fields['assigned_to']
    _style(form)
    if request.method == 'POST' and form.is_valid():
        msg = form.cleaned_data.get('message', '').strip()
        new_status = form.cleaned_data.get('status') or ''
        if not is_owner and g.status in ('CLOSED', 'REJECTED'):
            messages.error(request, 'This grievance is closed.')
            return redirect('grievance_detail', pk=g.pk)
        old = g.status
        if is_owner:
            if new_status and new_status != old:
                g.status = new_status
            if form.cleaned_data.get('assigned_to') is not None:
                g.assigned_to = form.cleaned_data['assigned_to']
            g.save()
        if msg or g.status != old:
            GrievanceUpdate.objects.create(grievance=g, author=request.user, message=msg,
                                           old_status=old if g.status != old else '',
                                           new_status=g.status if g.status != old else '')
            log_action(request, 'UPDATE', g, details=f'Grievance {g.tracking_id} updated')
            if is_owner and g.employee.user_id:
                _notify([g.employee.user], f'Update on your grievance {g.tracking_id}: {g.get_status_display()}',
                        f'/grievances/{g.pk}/')
            elif not is_owner:
                _notify(_owners(g.company), f'New comment on grievance {g.tracking_id}', f'/grievances/{g.pk}/')
            messages.success(request, 'Grievance updated.')
        return redirect('grievance_detail', pk=g.pk)
    return render(request, 'features/grievance_detail.html', {'g': g, 'form': form, 'is_owner': is_owner,
                                                              'updates': g.updates.select_related('author')})


@owner_or_employee_required
def grievance_attachment(request, pk):
    return _file(_grievance_for(request, pk).attachment)


# ================================================================ announcements
class AnnouncementForm(forms.ModelForm):
    class Meta:
        model = Announcement
        fields = ['title', 'message', 'audience', 'priority', 'publish_date', 'expiry_date']
        widgets = {'message': forms.Textarea(attrs={'rows': 4}),
                   'publish_date': forms.DateInput(attrs={'type': 'date'}),
                   'expiry_date': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['priority'].required = False            # a form posted without it (an older page) means Normal

    def clean_priority(self):
        return self.cleaned_data.get('priority') or 'NORMAL'

    def clean(self):
        c = super().clean()
        if c.get('expiry_date') and c.get('publish_date') and c['expiry_date'] < c['publish_date']:
            self.add_error('expiry_date', 'Expiry date must be on or after the publish date.')
        return c


@owner_or_employee_required
def announcements(request):
    company = request.user.company
    if effective_role(request.user) == 'EMPLOYEE':
        items = list(Announcement.visible_to(request.user))
        from .models_phase5 import AnnouncementRead
        for item in items:                      # opening the page marks them as read
            AnnouncementRead.objects.get_or_create(announcement=item, user=request.user)
        return render(request, 'features/announcements.html', {'items': items, 'is_owner': False})
    form = _style(AnnouncementForm(request.POST or None))
    if request.method == 'POST' and request.POST.get('archive'):
        a = get_object_or_404(Announcement, pk=request.POST['archive'], company=company)
        a.status = 'ARCHIVED'
        a.save(update_fields=['status'])
        messages.success(request, 'Announcement archived.')
        return redirect('announcements')
    if request.method == 'POST' and form.is_valid():
        a = form.save(commit=False)
        a.company, a.created_by = company, request.user
        a.save()                                # the post-save signal notifies exactly the audience chosen
        log_action(request, 'CREATE', a, details='Announcement published')
        messages.success(request, 'Announcement published.')
        return redirect('announcements')
    return render(request, 'features/announcements.html', {'items': Announcement.objects.filter(company=company),
                                                           'form': form, 'is_owner': True})


# ================================================================ loans / insurance / PT (HR)
class LoanForm(forms.ModelForm):
    balance_now = forms.DecimalField(
        required=False, min_value=0, max_digits=12, decimal_places=2, label='Balance amount now',
        help_text='Only if part of this loan is already repaid: enter what is still to be recovered. Leave empty for a new loan.')

    class Meta:
        model = Loan
        fields = ['employee', 'reference_no', 'loan_amount', 'interest_rate', 'tenure_months', 'emi_amount', 'start_date', 'notes']
        widgets = {'start_date': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, company, *a, **kw):
        super().__init__(*a, **kw)
        from .models import Employee
        self.company = company
        # loan-auto-ref: reference no and EMI may be left empty; they are filled in when the loan is saved
        self.fields['reference_no'].required = False
        self.fields['reference_no'].widget.attrs['placeholder'] = 'Auto (LN-year-001)'
        self.fields['emi_amount'].required = False
        self.fields['employee'].queryset = Employee.objects.filter(company=company)

    def clean(self):
        c = super().clean()
        bal, amt = c.get('balance_now'), c.get('loan_amount')
        if bal is not None and amt:
            if bal > amt:
                self.add_error('balance_now', 'The balance cannot be more than the loan amount.')
            elif bal == 0:
                self.add_error('balance_now', 'A balance of 0 means the loan is fully repaid, so there is nothing to add.')
        if c.get('emi_amount') and c.get('loan_amount') and c['emi_amount'] > c['loan_amount']:
            self.add_error('emi_amount', 'EMI cannot be more than the loan amount.')
        if c.get('reference_no') and Loan.objects.filter(company=self.company, reference_no=c['reference_no']).exists():
            self.add_error('reference_no', 'This loan reference already exists.')
        # loan-auto-ref: fill an empty EMI from amount, rate and months; fill an empty reference with the next LN-year-number
        if c.get('loan_amount') and c.get('tenure_months') and not c.get('emi_amount'):
            from decimal import Decimal as _D
            _n = int(c['tenure_months'])
            _r = _D(c.get('interest_rate') or 0) / _D(1200)
            _e = (c['loan_amount'] / _n) if _r == 0 else (c['loan_amount'] * _r * (1 + _r) ** _n / ((1 + _r) ** _n - 1))
            c['emi_amount'] = _e.quantize(_D('0.01'))
        if not c.get('reference_no') and 'reference_no' not in self.errors:
            _yr, _k = timezone.localdate().year, Loan.objects.filter(company=self.company).count() + 1
            while Loan.objects.filter(company=self.company, reference_no=f'LN-{_yr}-{_k:03d}').exists():
                _k += 1
            c['reference_no'] = f'LN-{_yr}-{_k:03d}'
        return c


class InsuranceForm(forms.ModelForm):
    class Meta:
        model = InsurancePolicy
        fields = ['employee', 'provider', 'policy_number', 'policy_type', 'sum_insured', 'employee_premium_monthly',
                  'employer_contribution_monthly', 'effective_from', 'effective_to']
        widgets = {'effective_from': forms.DateInput(attrs={'type': 'date'}), 'effective_to': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, company, *a, **kw):
        super().__init__(*a, **kw)
        from .models import Employee
        self.fields['employee'].queryset = Employee.objects.filter(company=company)


class PTSlabForm(forms.ModelForm):
    class Meta:
        model = ProfessionalTaxSlab
        fields = ['min_monthly_gross', 'max_monthly_gross', 'monthly_amount', 'february_amount']


@company_owner_required
def hr_loans(request):
    company = request.user.company
    form = _style(LoanForm(company, request.POST or None))
    if request.method == 'POST' and request.POST.get('loan_action') in ('approve', 'disburse', 'cancel'):
        from .loan_flow import approve_loan, cancel_loan
        act, pk = request.POST['loan_action'], request.POST.get('loan_id')
        get_object_or_404(Loan, pk=pk, company=company)
        if act == 'approve':
            error = approve_loan(request, pk)
            messages.error(request, error) if error else messages.success(request, 'Loan approved. You can now disburse it.')
        elif act == 'cancel':
            error = cancel_loan(request, pk)
            messages.error(request, error) if error else messages.success(request, 'Loan cancelled.')
        else:
            from .accounting import post_loan_disbursement
            entry, error = post_loan_disbursement(request, company, get_object_or_404(Loan, pk=pk, company=company))
            messages.error(request, error) if error else messages.success(request, f'Loan disbursed. Journal {entry.voucher_no} posted; EMIs start from the loan start month.')
        return redirect('hr_loans')
    if request.method == 'POST' and request.POST.get('close'):
        loan = get_object_or_404(Loan, pk=request.POST['close'], company=company)
        loan.status = 'CLOSED'
        loan.save(update_fields=['status'])
        messages.success(request, f'Loan {loan.reference_no} closed.')
        return redirect('hr_loans')
    if request.method == 'POST' and request.POST.get('repay'):
        from decimal import Decimal, InvalidOperation
        from .models_features import LoanPayment
        loan = get_object_or_404(Loan, pk=request.POST['repay'], company=company, status='ACTIVE')
        try:
            paid = Decimal(request.POST.get('repay_amount', '').strip())
        except InvalidOperation:
            paid = Decimal('0')
        paid = paid.quantize(Decimal('0.01'))
        if paid <= 0:
            messages.error(request, 'Enter the amount repaid (more than 0).')
        elif paid > loan.balance:
            messages.error(request, f'Repayment is more than the balance (\u20b9{loan.balance}). Loan {loan.reference_no} was not changed.')
        else:
            LoanPayment.objects.create(loan=loan, amount=paid, paid_on=timezone.localdate(), note=request.POST.get('repay_note', '')[:120],
                                       created_by=request.user)
            log_action(request, 'UPDATE', loan, details=f'Loan {loan.reference_no}: repayment {paid} recorded')
            if loan.balance <= 0:
                loan.status = 'CLOSED'
                loan.save(update_fields=['status'])
                messages.success(request, f'Repayment of \u20b9{paid} recorded. Loan {loan.reference_no} is fully repaid and closed.')
            else:
                messages.success(request, f'Repayment of \u20b9{paid} recorded. Balance is now \u20b9{loan.balance}.')
        return redirect('hr_loans')
    if request.method == 'POST' and form.is_valid():
        from .models_features import LoanPayment
        loan = form.save(commit=False)
        loan.company = company
        loan.status = 'PENDING'                 # a new loan must be approved and disbursed before payroll deducts it
        loan.save()
        bal = form.cleaned_data.get('balance_now')
        if bal is not None and bal < loan.loan_amount:
            LoanPayment.objects.create(loan=loan, amount=loan.loan_amount - bal, paid_on=timezone.localdate(),
                                       note='Already repaid before this loan was entered', created_by=request.user)
        log_action(request, 'CREATE', loan, details=f'Loan {loan.reference_no} added')
        if loan.employee.user_id:
            _notify([loan.employee.user], f'Loan {loan.reference_no} added: EMI {loan.emi_amount} from {loan.start_date:%b %Y}', '/me/')
        messages.success(request, 'Loan added. Approve it and then disburse it to start the EMIs.')
        return redirect('hr_loans')
    return render(request, 'features/hr_loans.html', {'form': form, 'items': Loan.objects.filter(company=company).select_related('employee')})


@company_owner_required
def hr_advances(request):
    """Record a salary advance (approved and paid out in one step) and see every employee's advance balance and history."""
    import math
    from decimal import Decimal, InvalidOperation
    from .accounting import post_loan_disbursement
    company = request.user.company
    if request.method == 'POST':
        emp = Employee.objects.filter(company=company, pk=request.POST.get('employee')).first()
        try:
            amount = Decimal(str(request.POST.get('amount', '')).replace(',', '').strip())
            recovery = Decimal(str(request.POST.get('monthly_recovery', '')).replace(',', '').strip())
            paid_on = datetime.date.fromisoformat(request.POST.get('paid_on', ''))
        except (InvalidOperation, ValueError):
            amount = recovery = None
        if emp is None or amount is None or amount <= 0 or recovery <= 0:
            messages.error(request, 'Choose the employee and enter a valid amount, monthly recovery and date.')
            return redirect('hr_advances')
        recovery = min(recovery, amount)
        with transaction.atomic():
            n = Loan.objects.filter(company=company, employee=emp, loan_type='SALARY_ADVANCE').count() + 1
            ref = f'ADV-{emp.employee_code}-{n:03d}'
            while Loan.objects.filter(company=company, reference_no=ref).exists():
                n += 1
                ref = f'ADV-{emp.employee_code}-{n:03d}'
            adv = Loan.objects.create(company=company, employee=emp, reference_no=ref, loan_type='SALARY_ADVANCE', loan_amount=amount,
                                      interest_rate=0, tenure_months=int(math.ceil(amount / recovery)), emi_amount=recovery,
                                      start_date=paid_on.replace(day=1), status='APPROVED', approved_by=request.user, approved_at=timezone.now(),
                                      notes=(request.POST.get('reference') or '')[:200])
            entry, error = post_loan_disbursement(request, company, adv)
            if error:
                transaction.set_rollback(True)
        if error:
            messages.error(request, error)
        else:
            messages.success(request, f'Advance {adv.reference_no} of Rs {amount} recorded for {emp.full_name}. Recovery Rs {recovery} a month from {paid_on:%b %Y}. Journal {entry.voucher_no} posted.')
        return redirect('hr_advances')
    advances = Loan.objects.filter(company=company, loan_type='SALARY_ADVANCE').select_related('employee').order_by('-created_at')
    summary = {}
    for a in advances:
        if a.status in ('ACTIVE', 'APPROVED'):
            s = summary.setdefault(a.employee_id, {'employee': a.employee, 'given': 0, 'balance': 0})
            s['given'] += a.loan_amount
            s['balance'] += a.balance
    return render(request, 'features/hr_advances.html', {'advances': advances, 'summary': sorted(summary.values(), key=lambda r: r['employee'].employee_code),
                  'employees': Employee.objects.filter(company=company).order_by('employee_code'), 'today': timezone.localdate().isoformat()})


@company_owner_required
def hr_loan_detail(request, pk):
    from .loan_flow import schedule_rows
    loan = get_object_or_404(Loan.objects.select_related('employee', 'approved_by'), pk=pk, company=request.user.company)
    history = loan.repayments.select_related('line__payroll_run').order_by('-line__payroll_run__created_at')
    return render(request, 'features/hr_loan_detail.html', {'loan': loan, 'rows': schedule_rows(loan), 'history': history,
                  'manual': loan.manual_payments.all(), 'journals': loan.journal_entries.all()})


@company_owner_required
def hr_insurance(request):
    company = request.user.company
    form = _style(InsuranceForm(company, request.POST or None))
    if request.method == 'POST' and request.POST.get('deactivate'):
        p = get_object_or_404(InsurancePolicy, pk=request.POST['deactivate'], company=company)
        p.status = 'INACTIVE'
        p.save(update_fields=['status'])
        messages.success(request, 'Policy deactivated.')
        return redirect('hr_insurance')
    if request.method == 'POST' and form.is_valid():
        p = form.save(commit=False)
        p.company = company
        p.save()
        log_action(request, 'CREATE', p, details='Insurance policy added')
        messages.success(request, 'Insurance policy added.')
        return redirect('hr_insurance')
    return render(request, 'features/hr_insurance.html', {'form': form, 'items': InsurancePolicy.objects.filter(company=company).select_related('employee')})


@company_owner_required
def hr_professional_tax(request):
    company = request.user.company
    form = _style(PTSlabForm(request.POST or None))
    if request.method == 'POST' and request.POST.get('delete'):
        get_object_or_404(ProfessionalTaxSlab, pk=request.POST['delete'], company=company).delete()
        messages.success(request, 'Slab deleted.')
        return redirect('hr_professional_tax')
    if request.method == 'POST' and form.is_valid():
        s = form.save(commit=False)
        s.company = company
        s.save()
        log_action(request, 'CREATE', s, details='Professional tax slab added')
        messages.success(request, 'Slab added.')
        return redirect('hr_professional_tax')
    return render(request, 'features/hr_pt.html', {'form': form, 'items': ProfessionalTaxSlab.objects.filter(company=company)})


# ================================================================ investment proofs
@owner_or_employee_required
def declaration_proof(request, pk):
    d = get_object_scoped(request, InvestmentDeclaration, employee_field='employee', pk=pk)
    return _file(d.proof_document)


@company_owner_required
def hr_declarations(request):
    items = InvestmentDeclaration.objects.filter(employee__company=request.user.company).select_related('employee')
    return render(request, 'features/hr_declarations.html', {'items': items})


# ================================================================ admin: demo request CRM
@admin_required
def admin_demo_list(request):
    qs = DemoRequest.objects.select_related('assigned_to')
    q_ = request.GET.get('q', '').strip()
    status = request.GET.get('status', '')
    if q_:
        qs = qs.filter(Q(request_code__icontains=q_) | Q(full_name__icontains=q_) | Q(company_name__icontains=q_)
                       | Q(email__icontains=q_) | Q(phone__icontains=q_))
    if status:
        qs = qs.filter(status=status)
    page = Paginator(qs, 20).get_page(request.GET.get('page'))
    return render(request, 'features/admin_demo_list.html', {'demos': page, 'q': q_, 'status': status,
                                                             'statuses': DemoRequest.STATUS_CHOICES})


class DemoUpdateForm(forms.Form):
    status = forms.ChoiceField(choices=DemoRequest.STATUS_CHOICES)
    assigned_to = forms.ModelChoiceField(queryset=User.objects.none(), required=False)
    follow_up_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    note = forms.CharField(widget=forms.Textarea(attrs={'rows': 3}), max_length=2000, required=False)


@admin_required
def admin_demo_detail(request, pk):
    demo = get_object_or_404(DemoRequest, pk=pk)
    form = DemoUpdateForm(request.POST or None, initial={'status': demo.status, 'assigned_to': demo.assigned_to_id,
                                                         'follow_up_date': demo.follow_up_date})
    form.fields['assigned_to'].queryset = User.objects.filter(Q(is_superuser=True) | Q(role='ADMIN'), is_active=True)
    _style(form)
    if request.method == 'POST' and form.is_valid():
        c = form.cleaned_data
        changes = []
        if c['status'] != demo.status:
            changes.append(f'Status: {demo.get_status_display()} -> {dict(DemoRequest.STATUS_CHOICES)[c["status"]]}')
            demo.status = c['status']
        if (c['assigned_to'].pk if c['assigned_to'] else None) != demo.assigned_to_id:
            changes.append(f'Assigned to: {c["assigned_to"] or "nobody"}')
            demo.assigned_to = c['assigned_to']
        if c['follow_up_date'] != demo.follow_up_date:
            changes.append(f'Follow-up: {c["follow_up_date"] or "none"}')
            demo.follow_up_date = c['follow_up_date']
        demo.reviewed_at = timezone.now()
        demo.save()
        if changes or c['note']:
            DemoRequestActivity.objects.create(demo=demo, actor=request.user, action='; '.join(changes) or 'Note added',
                                               note=c['note'])
            log_action(request, 'UPDATE', demo, details=f'Demo {demo.request_code} updated')
        messages.success(request, 'Demo request updated.')
        return redirect('admin_demo_detail', pk=demo.pk)
    return render(request, 'features/admin_demo_detail.html', {'demo': demo, 'form': form,
                                                               'activities': demo.activities.select_related('actor')})