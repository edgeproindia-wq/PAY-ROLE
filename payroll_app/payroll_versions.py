"""Approved payroll cannot be changed silently.

* Approving a run stores a numbered version (the figures of every employee) - "Approved v1".
* A run that is Approved cannot be reprocessed or sent back. The owner must REOPEN it with a reason; the approved figures are
  kept as a version and an audit entry is written.
* After a reopen the run is recalculated and approved again: that is the next version, and the history shows what changed.
* As a last safety net, saving a changed salary figure on a line of an Approved or Released run is refused."""
import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models.signals import pre_save
from django.dispatch import receiver

from .models import PayrollRunLine
from .models_payroll_versions import PayrollRunVersion

MONEY_FIELDS = ['basic', 'hra', 'conveyance', 'special_allowance', 'gross_salary', 'lop_days', 'lop_amount', 'arrears', 'reimbursements',
                'total_earnings', 'pf', 'esi', 'tds', 'professional_tax', 'loan_deduction', 'advance_deduction', 'insurance_deduction',
                'other_earnings', 'other_deductions', 'total_deductions', 'net_pay']
FROZEN = ('APPROVED', 'RELEASED')


def _d(v):
    return str(Decimal(v or 0).quantize(Decimal('0.01')))


def snapshot(run, kind, user=None, reason=''):
    """Store the run's current figures as the next version. kind: APPROVED or REOPENED."""
    rows, gross, ded, net = [], Decimal('0'), Decimal('0'), Decimal('0')
    for ln in run.lines.select_related('employee').order_by('employee__employee_code'):
        rows.append({'code': ln.employee.employee_code, 'name': ln.employee.full_name,
                     'gross': _d(ln.gross_salary), 'deductions': _d(ln.total_deductions), 'net': _d(ln.net_pay)})
        gross += ln.gross_salary or 0
        ded += ln.total_deductions or 0
        net += ln.net_pay or 0
    last = run.versions.order_by('-number').first()
    return PayrollRunVersion.objects.create(
        run=run, number=(last.number if last else 0) + 1, kind=kind, reason=(reason or '').strip(), created_by=user if getattr(user, 'pk', None) else None,
        employees=len(rows), total_gross=gross, total_deductions=ded, total_net=net, data=json.dumps(rows))


def _rows(version):
    try:
        return {r['code']: r for r in json.loads(version.data or '[]')}
    except ValueError:
        return {}


def changes(old, new, limit=25):
    """What differs between two versions: employees added, removed or with a different net pay."""
    a, b, out = _rows(old), _rows(new), []
    for code in sorted(set(a) | set(b)):
        if code not in a:
            out.append({'code': code, 'name': b[code]['name'], 'what': 'Added', 'old': '', 'new': b[code]['net']})
        elif code not in b:
            out.append({'code': code, 'name': a[code]['name'], 'what': 'Removed', 'old': a[code]['net'], 'new': ''})
        elif a[code]['net'] != b[code]['net'] or a[code]['gross'] != b[code]['gross'] or a[code]['deductions'] != b[code]['deductions']:
            out.append({'code': code, 'name': b[code]['name'], 'what': 'Changed', 'old': a[code]['net'], 'new': b[code]['net']})
    return out[:limit], max(len(out) - limit, 0)


def history(run):
    """Versions of a run, newest first; each carries what changed compared with the earlier APPROVED version."""
    versions = list(run.versions.select_related('created_by').order_by('number'))
    out, last_approved = [], None
    for v in versions:
        item = {'v': v, 'changes': [], 'more': 0}
        if v.kind == 'APPROVED':
            if last_approved is not None:
                item['changes'], item['more'] = changes(last_approved, v)
            last_approved = v
        out.append(item)
    return out[::-1]


@receiver(pre_save, sender=PayrollRunLine, dispatch_uid='payroll_frozen_line_guard')
def refuse_silent_edit(sender, instance, raw=False, **kwargs):
    if raw or instance.pk is None or instance._state.adding:
        return
    old = PayrollRunLine.objects.filter(pk=instance.pk).select_related('payroll_run').first()
    if old is None or old.payroll_run.status not in FROZEN:
        return
    for f in MONEY_FIELDS:
        if getattr(old, f) != getattr(instance, f):
            raise ValidationError(f"Payroll for {old.payroll_run.month} is {old.payroll_run.get_status_display().lower()}: salary figures cannot be changed. "
                                  "Reopen the run (owner, with a reason) and approve it again as a new version.")
