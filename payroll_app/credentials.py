"""Automatic User ID / default-password management.

* Company ID is generated when the platform admin approves a company.
* Employee login (username = emp<company>-<Employee ID>, sign in with the Employee ID) is
  generated when an employee is created.
* Default passwords are random, hashed with Django's hashers (never stored in plain text)
  and flagged must_change_password. The plain text exists only in the server session until it
  is shown once on the credentials page, and in the email sent to the person.
* ForcePasswordChangeMiddleware sends flagged users to the change-password page and keeps
  Payroll Admins on payroll pages only.
"""
import logging
import secrets

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse
from django.views.decorators.http import require_POST

from .audit import log_action
from .models import Company, Employee, User
from .permissions import company_owner_required

logger = logging.getLogger(__name__)
SESSION_KEY = 'issued_credentials'
_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789'
_SYMBOLS = '@#$%&*'


def generate_password(length=12):
    """Random, unambiguous, always has upper, lower, digit and symbol."""
    while True:
        pw = ''.join(secrets.choice(_ALPHABET) for _ in range(length - 1)) + secrets.choice(_SYMBOLS)
        pw = ''.join(secrets.SystemRandom().sample(pw, len(pw)))
        if (any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw)):
            return pw


def ensure_company_code(company):
    if not company.company_code:
        code = f'CMP{company.pk:04d}'
        company.company_code = code
        company.save(update_fields=['company_code'])
    return company.company_code


def set_default_password(user, save=True):
    pw = generate_password()
    user.set_password(pw)
    user.must_change_password = True
    if save:
        user.save(update_fields=['password', 'must_change_password'])
    return pw


def employee_username(employee):
    base = f"emp{employee.company_id}-{employee.employee_code}".lower().replace(' ', '')[:140]
    username, n = base, 1
    while User.objects.filter(username__iexact=username).exists():
        n += 1
        username = f'{base}-{n}'
    return username


def create_employee_login(employee):
    """Create (or return None if one exists) the employee's login. Returns (user, plain_password)."""
    if employee.user_id:
        return None, None
    pw = generate_password()
    user = User(username=User.normalize_username(employee_username(employee)), role='EMPLOYEE', company=employee.company,
                email=employee.email or '', first_name=employee.first_name, last_name=employee.last_name,
                must_change_password=True)
    user.set_password(pw)
    user.save()
    employee.user = user
    employee.save(update_fields=['user'])
    return user, pw


def stash(request, entries):
    """Keep credentials in the session until the one-time page shows them."""
    request.session[SESSION_KEY] = (request.session.get(SESSION_KEY) or []) + entries
    request.session.modified = True


def email_credentials(request, user, login_id, password, label):
    from .views import send_email_safe
    to = user.email
    if not to:
        return False
    link = request.build_absolute_uri(reverse('login'))
    ok, err = send_email_safe(
        'Your Namma Payroll login',
        f"Hello {user.get_full_name() or user.username},\n\nYour {label} login has been created.\n\n"
        f"Sign in: {link}\nLogin ID: {login_id}\nTemporary password: {password}\n\n"
        "You will be asked to choose a new password the first time you sign in.\n",
        [to])
    if not ok:
        logger.warning('Credential email to user #%s failed: %s', user.pk, err)
    return ok


def entry(request, user, login_id, password, label, extra=''):
    emailed = email_credentials(request, user, login_id, password, label)
    return {'name': user.get_full_name() or user.username, 'label': label, 'login_id': login_id,
            'password': password, 'emailed': emailed, 'extra': extra, 'email': user.email}


@login_required
def issued_credentials(request):
    """One-time display: the list is removed from the session as it is rendered."""
    entries = request.session.pop(SESSION_KEY, [])
    resp = render(request, 'features/issued_credentials.html', {'entries': entries})
    resp['Cache-Control'] = 'no-store'
    return resp


@company_owner_required
@require_POST
def employee_reset_password(request, pk):
    emp = Employee.objects.filter(pk=pk, company=request.user.company, user__isnull=False).select_related('user').first()
    if emp is None:
        messages.error(request, 'That employee has no login to reset.')
        return redirect('employee_master')
    pw = set_default_password(emp.user)
    log_action(request, 'UPDATE', emp, details=f'Password reset for {emp.employee_code}')
    stash(request, [entry(request, emp.user, emp.employee_code, pw, 'Employee')])
    return redirect('issued_credentials')


@company_owner_required
def payroll_admins(request):
    """Owner page: create / reset Payroll Admin logins (payroll pages only)."""
    company = request.user.company
    if request.user.role != 'COMPANY_OWNER':
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create':
            name = (request.POST.get('name') or '').strip()[:60]
            email = (request.POST.get('email') or '').strip().lower()
            if not name or '@' not in email:
                messages.error(request, 'Enter the name and a valid email.')
                return redirect('payroll_admins')
            base = f"pay{company.pk}-{''.join(ch for ch in name.lower() if ch.isalnum())[:20] or 'user'}"
            username, n = base, 1
            while User.objects.filter(username__iexact=username).exists():
                n += 1
                username = f'{base}{n}'
            pw = generate_password()
            u = User(username=username, role='PAYROLL_ADMIN', company=company, email=email, first_name=name,
                     must_change_password=True)
            u.set_password(pw)
            u.save()
            log_action(request, 'CREATE', company, details=f'Payroll admin login {username} created')
            stash(request, [entry(request, u, username, pw, 'Payroll Admin')])
            return redirect('issued_credentials')
        if action in ('reset', 'toggle'):
            u = User.objects.filter(pk=request.POST.get('user'), company=company, role='PAYROLL_ADMIN').first()
            if u is None:
                messages.error(request, 'Unknown user.')
                return redirect('payroll_admins')
            if action == 'reset':
                pw = set_default_password(u)
                log_action(request, 'UPDATE', company, details=f'Payroll admin {u.username} password reset')
                stash(request, [entry(request, u, u.username, pw, 'Payroll Admin')])
                return redirect('issued_credentials')
            u.is_active = not u.is_active
            u.save(update_fields=['is_active'])
            messages.success(request, f"{u.username} {'enabled' if u.is_active else 'disabled'}.")
        return redirect('payroll_admins')
    admins = User.objects.filter(company=company, role='PAYROLL_ADMIN').order_by('username')
    return render(request, 'features/payroll_admins.html', {'admins': admins})


# ------------------------------------------------------------------ password views
class ForcedPasswordChangeView(auth_views.PasswordChangeView):
    template_name = 'auth/password_change.html'

    def form_valid(self, form):
        if form.cleaned_data['old_password'] == form.cleaned_data['new_password1']:
            form.add_error('new_password1', 'Choose a password different from the current one.')
            return self.form_invalid(form)
        resp = super().form_valid(form)          # saves + keeps the session logged in
        if self.request.user.must_change_password:
            User.objects.filter(pk=self.request.user.pk).update(must_change_password=False)
        return resp

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx['forced'] = self.request.user.must_change_password
        return ctx


class ClearFlagResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = 'auth/password_reset_confirm.html'

    def form_valid(self, form):
        resp = super().form_valid(form)
        User.objects.filter(pk=form.user.pk).update(must_change_password=False)
        return resp


# ------------------------------------------------------------------ middleware
# URL names a Payroll Admin may open (salary, payroll runs, payslips, statutory reports).
PAYROLL_ADMIN_ALLOWED = {
    'dashboard', 'salary_structure', 'salary_structure_edit', 'salary_structure_delete', 'payslips', 'payslip_detail', 'payslip_pdf', 'payslips_export_csv',
    'payslips_export_excel', 'payslip_history', 'email_payslip', 'generate_payslip', 'statutory_compliance',
    'income_tax', 'compliance_reports', 'payroll_cost_report', 'pending_payroll_report', 'payroll_run_detail',
    'payroll_run_download_docx', 'payroll_run_download_pdf', 'payroll_combined', 'payroll_processing', 'payroll_preview', 'payroll_validation',
    'payroll_approval', 'payroll_release', 'arrears', 'full_final_settlement', 'bank_transfer', 'bank_payment_update',
    'download_pdf', 'failed_transaction_report', 'payment_states', 'salary_transfer_file', 'reports_analytics',
    'hr_pay_components', 'hr_loans', 'hr_loan_detail', 'hr_advances', 'hr_professional_tax', 'hr_form16', 'notifications', 'notification_mark_read',
    'logout', 'post_login_redirect', 'post_login_employee_aware', 'password_change', 'password_change_done',
    'issued_credentials',
    'ledger_list', 'ledger_sheet', 'ledger_save', 'ledger_status', 'ledger_export_xlsx', 'ledger_export_pdf',
}
_ALWAYS = {'password_change', 'password_change_done', 'logout', 'login'}


class ForcePasswordChangeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            try:
                name = resolve(request.path_info).url_name
            except Resolver404:
                name = None
            if user.must_change_password and name not in _ALWAYS and not request.path_info.startswith(('/static/', '/media/')):
                if request.method == 'GET':
                    messages.info(request, 'Please set a new password to continue.')
                return redirect(reverse('password_change'))
            if user.role == 'PAYROLL_ADMIN' and not user.is_superuser and name is not None \
                    and name not in PAYROLL_ADMIN_ALLOWED and not request.path_info.startswith(('/static/', '/media/')):
                from django.core.exceptions import PermissionDenied
                raise PermissionDenied('Payroll Admin logins can open payroll pages only.')
        return self.get_response(request)
