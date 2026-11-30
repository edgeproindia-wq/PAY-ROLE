"""Backend role-based access control helpers.

These are enforced server-side on every view — hiding a sidebar link is
never treated as sufficient protection on its own.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect


def effective_role(user):
    """Superusers are platform admins even if their stored role was left at the default."""
    return 'ADMIN' if user.is_superuser else getattr(user, 'role', None)


def role_required(*allowed_roles):
    """Restrict a view to the listed roles. ADMIN passes only where it is listed:
    the platform admin manages companies, not other companies' payroll data.
    Must be combined with @login_required (role_required applies it automatically)."""

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if effective_role(user) == 'ADMIN':
                if 'ADMIN' in allowed_roles:
                    return view_func(request, *args, **kwargs)
                raise PermissionDenied("Platform admins cannot open company payroll pages.")
            # A company suspended/rejected while its users are logged in must
            # lose access immediately, not at their next login.
            if user.company_id is None or user.company.status != 'APPROVED':
                logout(request)
                messages.error(request, 'Your company account is not active. Please contact support.')
                return redirect('login')
            if user.role == 'EMPLOYEE' and not hasattr(user, 'employee_profile'):
                raise PermissionDenied("Your login is not linked to an employee record. Contact your HR admin.")
            # Payroll Admin = company staff limited to payroll pages (enforced by
            # ForcePasswordChangeMiddleware's allow-list); decorators treat it as owner-level.
            role = 'COMPANY_OWNER' if user.role == 'PAYROLL_ADMIN' else getattr(user, 'role', None)
            if role in allowed_roles:
                return view_func(request, *args, **kwargs)
            raise PermissionDenied("You do not have permission to access this page.")
        return _wrapped
    return decorator


def admin_required(view_func):
    return role_required('ADMIN')(view_func)


def company_owner_required(view_func):
    return role_required('COMPANY_OWNER')(view_func)


def owner_or_admin_required(view_func):
    return role_required('COMPANY_OWNER', 'ADMIN')(view_func)


def any_authenticated_required(view_func):
    return role_required('ADMIN', 'COMPANY_OWNER', 'EMPLOYEE')(view_func)


def owner_or_employee_required(view_func):
    """Company payroll pages: company owner or employee, never the platform admin."""
    return role_required('COMPANY_OWNER', 'EMPLOYEE')(view_func)


def get_user_company(request):
    """Return the company a non-admin user is scoped to, or None for ADMIN
    (meaning: no restriction / sees everything)."""
    user = request.user
    if user.is_superuser or user.role == 'ADMIN':
        return None
    return user.company


def scope_employees(request, queryset):
    """Restrict an Employee queryset by the caller's role.
    ADMIN: no restriction.
    COMPANY_OWNER: only employees of their own company.
    EMPLOYEE: only their own employee record.
    """
    user = request.user
    if effective_role(user) == 'ADMIN':
        return queryset.none()  # platform admin never reads company payroll data
    if user.role in ('COMPANY_OWNER', 'PAYROLL_ADMIN'):
        return queryset.filter(company=user.company)
    if user.role == 'EMPLOYEE':
        return queryset.filter(user=user)
    return queryset.none()


def scope_by_employee_fk(request, queryset, employee_field='employee'):
    """Restrict any queryset that has a FK to Employee (attendance, leave,
    reimbursement, payslips, etc.) using the same rules as scope_employees."""
    user = request.user
    if effective_role(user) == 'ADMIN':
        return queryset.none()  # platform admin never reads company payroll data
    if user.role in ('COMPANY_OWNER', 'PAYROLL_ADMIN'):
        return queryset.filter(**{f'{employee_field}__company': user.company})
    if user.role == 'EMPLOYEE':
        return queryset.filter(**{employee_field: getattr(user, 'employee_profile', None)})
    return queryset.none()


def get_object_scoped(request, model, employee_field='employee', **lookup):
    """get_object_or_404 that also enforces company/employee isolation,
    closing IDOR holes on direct URL/PK access."""
    obj = get_object_or_404(model, **lookup)
    user = request.user
    if effective_role(user) == 'ADMIN':
        raise PermissionDenied("Platform admins cannot open company payroll records.")
    target = obj
    for part in employee_field.split('__'):
        target = getattr(target, part, None)
        if target is None:
            break
    if user.role in ('COMPANY_OWNER', 'PAYROLL_ADMIN'):
        emp = obj if employee_field == '' else getattr(obj, employee_field.split('__')[0], obj)
        company = getattr(emp, 'company', None) if hasattr(emp, 'company') else None
        if company is None and hasattr(obj, 'company'):
            company = obj.company
        if company != user.company:
            raise PermissionDenied("You cannot access another company's data.")
    elif user.role == 'EMPLOYEE':
        emp = getattr(obj, employee_field.split('__')[0], obj) if employee_field else obj
        if emp != getattr(user, 'employee_profile', None):
            raise PermissionDenied("You cannot access another employee's data.")
    return obj
