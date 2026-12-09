"""Platform admin: 'Login check' for a client company. Shows why its owner can or cannot sign in, and tests a typed password."""
from django.shortcuts import get_object_or_404, render
from django.urls import path

from .backends import find_login_users
from .models import Company, User
from .permissions import admin_required


@admin_required
def login_check(request, pk):
    company = get_object_or_404(Company, pk=pk)
    owners = list(User.objects.filter(company=company, role='COMPANY_OWNER').order_by('pk'))
    code = company.company_code or ''
    ids = []
    for o in owners:
        ids.append(o.username)
        if o.email:
            ids.append(o.email)
    if code:
        ids.append(code)
    lookups = []
    for ident in ids:
        found = find_login_users(ident)
        lookups.append({'ident': ident, 'count': len(found),
                        'ok': len(found) == 1 and found[0].company_id == company.pk and found[0].role == 'COMPANY_OWNER'})
    typed = None
    password = request.POST.get('password', '') if request.method == 'POST' else ''
    if password and owners:
        typed = {'ok': owners[0].check_password(password),
                 'trimmed_ok': password != password.strip() and owners[0].check_password(password.strip()),
                 'length': len(password)}
    rows = []
    for o in owners:
        problems = []
        if not o.is_active:
            problems.append('Account is inactive')
        if not o.email_verified:
            problems.append('Email not verified')
        if company.status != 'APPROVED':
            problems.append('Company status is %s' % company.get_status_display())
        if not o.has_usable_password():
            problems.append('No usable password set')
        rows.append({'user': o, 'problems': problems})
    return render(request, 'admin_panel/login_check.html', {
        'company': company, 'rows': rows, 'lookups': lookups, 'typed': typed, 'owner_count': len(owners)})


urlpatterns = [path('admin-panel/companies/<int:pk>/login-check/', login_check, name='admin_login_check')]
