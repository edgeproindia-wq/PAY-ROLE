def role_context(request):
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {'is_admin_role': False, 'is_company_owner': False, 'is_employee_role': False, 'is_payroll_admin': False}
    return {
        'company_logo_uri': _company_logo_uri(user),
        'is_admin_role': user.is_superuser or user.role == 'ADMIN',
        'is_company_owner': user.role in ('COMPANY_OWNER', 'PAYROLL_ADMIN') and not user.is_superuser,
        'is_payroll_admin': user.role == 'PAYROLL_ADMIN',
        'is_employee_role': user.role == 'EMPLOYEE' and not user.is_superuser,
    }

def _company_logo_uri(user):
    """Logo of the company this user belongs to (never another company's); empty for the platform admin."""
    if user.is_superuser or user.role == 'ADMIN' or not getattr(user, 'company_id', None):
        return ''
    try:
        from .models import CompanySettings
        data = CompanySettings.objects.filter(company_id=user.company_id).values_list('logo_data', flat=True).first()
    except Exception:
        return ''
    return 'data:image/png;base64,' + data if data else ''

