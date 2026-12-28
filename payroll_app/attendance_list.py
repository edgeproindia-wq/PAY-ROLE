"""Attendance records list helpers: filters (date, status, name), rows per page and compact page numbers. Reads only."""
import datetime
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.utils import timezone

STATUSES = [('PRESENT', 'Present'), ('ABSENT', 'Absent'), ('HALF_DAY', 'Half Day'), ('LEAVE', 'On Leave')]
SIZES = (10, 25, 50, 100)


def page_links(current, total, span=2):
    """[1, 0, 8, 9, 10, 11, 12, 0, 179]: 0 means an ellipsis."""
    keep = {1, total} | set(range(max(1, current - span), min(total, current + span) + 1))
    out, last = [], 0
    for p in sorted(keep):
        if last and p - last > 1:
            out.append(0)
        out.append(p)
        last = p
    return out


def filtered_page(request, qs, default_size=10):
    g = request.GET
    q = (g.get('q') or '').strip()
    st = g.get('st') if g.get('st') in dict(STATUSES) else ''
    br = (g.get('branch') or '').strip()
    br = br if br == 'none' or br.isdigit() else ''
    try:
        d = datetime.datetime.strptime((g.get('d') or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        d = None
    try:
        per = int(g.get('per'))
    except (TypeError, ValueError):
        per = default_size
    per = per if per in SIZES else default_size
    if d:
        qs = qs.filter(date=d)
    if st:
        qs = qs.filter(status=st)
    if br:
        from django.db.models import Q as _Q
        if br == 'none':
            qs = qs.filter(_Q(employee__org_allocation__isnull=True) | _Q(employee__org_allocation__branch__isnull=True))
        else:
            qs = qs.filter(employee__org_allocation__branch_id=int(br))
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(employee__first_name__icontains=q) | Q(employee__last_name__icontains=q) | Q(employee__employee_code__icontains=q))
    paginator = Paginator(qs, per)
    page = paginator.get_page(g.get('page'))
    keep = {k: v for k, v in (('q', q), ('d', d.isoformat() if d else ''), ('st', st), ('branch', br), ('per', per if per != default_size else ''),
                              ('employee', g.get('employee') or ''), ('month', g.get('month') or '')) if v}
    page.af = {'q': q, 'd': d.isoformat() if d else '', 'st': st, 'per': per, 'sizes': SIZES, 'statuses': STATUSES,
               'today': timezone.localdate().isoformat(), 'active': bool(q or d or st or br), 'branch': br, 'branches': _company_branches(request),
               'qs': (urlencode(keep) + '&') if keep else '', 'links': page_links(page.number, paginator.num_pages)}
    return page


def _company_branches(request):
    try:
        from .org_models import Branch
        return list(Branch.objects.filter(company=request.user.company, is_active=True).order_by('-is_head_office', 'name'))
    except Exception:
        return []
