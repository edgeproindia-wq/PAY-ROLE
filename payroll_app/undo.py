"""Undo for deletes.

Every delete a user makes in the app is copied (with everything deleted together with it) into the recycle bin
before it happens. Right after the delete a bar offers "Undo"; the Recycle Bin page keeps it for 30 days.

Only deletes of everyday records are offered (employees, salary templates and components, shifts, branches,
departments, policies, documents ...). A delete that also removes payroll, journals, bank or ledger rows is never
offered, because putting those back could leave the books wrong. Nothing here changes how a delete works.
"""
import json
import threading
import uuid
from datetime import timedelta

from django.apps import apps
from django.contrib import messages
from django.core import serializers
from django.db import IntegrityError, connection, transaction
from django.db.models.signals import pre_delete, pre_save
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST

from .permissions import role_required

KEEP_DAYS = 30
MAX_RECORDS = 3000
MAX_EDITS = 25               # an import that changes more records than this is not offered as one Undo
NOISE_FIELDS = {'version', 'updated_at', 'modified_at', 'last_modified', 'last_login'}

# deletes of these are offered for undo
ROOTS = {
    'Employee', 'SalaryStructure', 'SalaryTemplate', 'SalaryTemplateLine', 'SalaryComponent', 'PayComponent',
    'ProfessionalTaxSlab', 'Shift', 'ShiftAssignment', 'Branch', 'Department', 'Designation', 'CostCentre',
    'Project', 'EmployeeAllocation', 'WorkingCalendar', 'CalendarDay', 'EmployeeDocument', 'Announcement',
    'InsurancePolicy', 'LeavePolicy', 'StatutoryRule', 'LedgerMapping', 'FinancialYear', 'Grievance',
    'AttendanceRequest', 'LeaveRequest', 'Reimbursement', 'InvestmentDeclaration', 'ShiftAllowance',
    'AttendancePolicy', 'EmployeeCalendar', 'ProfilePhoto', 'BiometricDevice', 'BiometricIdMap', 'Loan',
}
# a delete that touches any of these is never offered for undo
PROTECTED = {
    'PayrollRun', 'PayrollRunLine', 'JournalEntry', 'JournalLine', 'JournalPaymentLink', 'LoanRepayment',
    'LoanPayment', 'BankBatch', 'BankBatchItem', 'BankPayment', 'LedgerEntry', 'EmployeeLedger',
    'FullFinalSettlement', 'PayCycle', 'AttendanceLock', 'ArrearsRecord', 'LeaveEncashment',
}
# not copied at all (logs, one-time codes, very large tables)
SKIP = {'AuditLog', 'EmailOTP', 'BiometricPairing', 'BiometricPunch', 'Notification', 'DeletedRecord',
        'AnnouncementRead', 'GrievanceUpdate'}
NO_UNDO_URLS = {'employee_reset'}          # "clear all employees" is a deliberate wipe

_state = threading.local()


def _items():
    return getattr(_state, 'items', None)


def _capture(sender, instance, **kwargs):
    items = _items()
    if items is None or sender._meta.app_label != 'payroll_app' or sender.__name__ in SKIP:
        return
    if len(items) > MAX_RECORDS:
        return
    try:
        data = serializers.serialize('json', [instance])
        try:
            label = str(instance)[:240]
        except Exception:
            label = f'{sender.__name__} #{instance.pk}'
        items.append({'model': sender._meta.label, 'name': sender.__name__, 'pk': str(instance.pk),
                      'label': label, 'data': data})
    except Exception:
        items.append({'model': sender._meta.label, 'name': sender.__name__, 'pk': str(instance.pk),
                      'label': '', 'data': None})          # could not be copied, so this delete is not undoable


pre_delete.connect(_capture, dispatch_uid='payroll_undo_capture')


def _capture_edit(sender, instance, raw=False, update_fields=None, **kwargs):
    """Before a saved record is changed, keep its old values so the change can be undone."""
    items = _items()
    if items is None or raw or sender._meta.app_label != 'payroll_app':
        return
    name = sender.__name__
    if name in PROTECTED:
        _state.protected = True               # payroll / books are being changed: no Undo for this request
        return
    if name not in ROOTS or instance.pk is None or instance._state.adding:
        return
    edits = _state.edits
    key = (sender._meta.label, str(instance.pk))
    if any((e['model'], e['pk']) == key for e in edits):
        return                                # keep the first (original) values
    if len(edits) >= MAX_EDITS:
        _state.too_many = True
        return
    try:
        old = sender._base_manager.filter(pk=instance.pk).first()
        if old is None:
            return
        old_json = serializers.serialize('json', [old])
        new_json = serializers.serialize('json', [instance])
        a, b = json.loads(old_json)[0]['fields'], json.loads(new_json)[0]['fields']
        names = set(a) | set(b)
        if update_fields:
            names &= {f.name for f in sender._meta.concrete_fields if f.name in update_fields or f.attname in update_fields}
        if all(a.get(f) == b.get(f) for f in names if f not in NOISE_FIELDS):
            return                            # nothing really changed
        try:
            label = str(old)[:240]
        except Exception:
            label = f'{name} #{instance.pk}'
        edits.append({'model': sender._meta.label, 'name': name, 'pk': str(instance.pk), 'label': label, 'data': old_json})
    except Exception:
        _state.too_many = True                # could not copy it: do not offer a half Undo


pre_save.connect(_capture_edit, dispatch_uid='payroll_undo_capture_edit')


class UndoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _state.items = []
        _state.edits = []
        _state.protected = False
        _state.too_many = False
        try:
            response = self.get_response(request)
            if request.method == 'POST' and response.status_code < 400:
                try:
                    self._save(request)
                except Exception:           # the undo copy must never break a delete that already happened
                    import logging
                    logging.getLogger(__name__).exception('Could not store the undo copy')
            return response
        finally:
            _state.items = None
            _state.edits = []

    def _save(self, request):
        items = _items() or []
        match = getattr(request, 'resolver_match', None)
        if match and match.url_name in NO_UNDO_URLS:
            return
        edits = getattr(_state, 'edits', None) or []
        edited_only = False
        if not items:
            if not edits or getattr(_state, 'protected', False) or getattr(_state, 'too_many', False):
                return
            items, edited_only = edits, True
        names = {i['name'] for i in items}
        if (names & PROTECTED) or not (names & ROOTS) or len(items) > MAX_RECORDS or any(i['data'] is None for i in items):
            return
        from .models_undo import DeletedRecord
        user = request.user if getattr(request, 'user', None) and request.user.is_authenticated else None
        company = getattr(user, 'company', None) if user and not user.is_superuser and getattr(user, 'role', '') != 'ADMIN' else None
        kind = 'EDIT' if edited_only else 'DELETE'
        roots = [i for i in items if i['name'] in ROOTS]
        summary = ', '.join(f"{r['name']} {r['label']}".strip() for r in roots[:3])
        if len(roots) > 3:
            summary += f' and {len(roots) - 3} more'
        batch = str(uuid.uuid4())
        DeletedRecord.objects.bulk_create([
            DeletedRecord(batch=batch, seq=n, company=company, actor=user, model_label=i['model'], object_pk=i['pk'],
                          label=i['label'], summary=summary[:300], data=i['data'], kind=kind)
            for n, i in enumerate(items)
        ])
        from .permissions import effective_role
        if user and effective_role(user) in ('COMPANY_OWNER', 'ADMIN'):      # only people who can press Undo see the bar
            request.session['undo_last'] = {'batch': batch, 'label': summary[:120] or 'Record', 'kind': kind}


def undo_context(request):
    """Gives base.html the "Undo" bar for the delete the user just made."""
    try:
        if request.user.is_authenticated and hasattr(request, 'session'):
            return {'undo_last': request.session.pop('undo_last', None)}
    except Exception:
        pass
    return {}


def _visible(request):
    from .models_undo import DeletedRecord
    qs = DeletedRecord.objects.filter(restored_at__isnull=True)
    if request.user.is_superuser or getattr(request.user, 'role', '') == 'ADMIN':
        return qs.filter(company__isnull=True)
    return qs.filter(company=request.user.company)


def restore_batch(records):
    """Put a deleted batch back, parents first. Returns (ok, message)."""
    from .models import Employee, User
    records = sorted(records, key=lambda r: -r.seq)
    try:
        with transaction.atomic():
            restored = []
            for r in records:
                model = apps.get_model(r.model_label)
                if r.kind == 'EDIT':
                    if not model._base_manager.filter(pk=r.object_pk).exists():
                        return False, 'That record has been deleted since, so the change cannot be undone.'
                elif model._default_manager.filter(pk=r.object_pk).exists():
                    continue
                for obj in serializers.deserialize('json', r.data):
                    obj.save()
                    restored.append(obj.object)
            connection.check_constraints()
            for obj in restored:
                if isinstance(obj, Employee) and obj.user_id and not any(r.kind == 'EDIT' for r in records):       # the delete had switched the login off
                    User.objects.filter(pk=obj.user_id, is_active=False).update(is_active=True)
    except IntegrityError:
        return False, ('Could not put it back, because something it depends on has been deleted or '
                       'a record with the same code now exists.')
    now = timezone.now()
    for r in records:
        r.restored_at = now
        r.save(update_fields=['restored_at'])
    return True, 'Restored.'


@require_POST
@role_required('COMPANY_OWNER', 'ADMIN')
def undo_restore(request, batch):
    records = list(_visible(request).filter(batch=batch))
    if not records:
        messages.error(request, 'Nothing to restore. It may already be restored or older than 30 days.')
    else:
        ok, text = restore_batch(records)
        if ok:
            messages.success(request, ('Change undone: ' if records[0].kind == 'EDIT' else 'Restored: ') + f'{records[0].summary or records[0].label}.')
        else:
            messages.error(request, text)
    return redirect(request.POST.get('next') or 'recycle_bin') if (request.POST.get('next') or '').startswith('/') else redirect('recycle_bin')


@role_required('COMPANY_OWNER', 'ADMIN')
def recycle_bin(request):
    from .models_undo import DeletedRecord
    DeletedRecord.objects.filter(deleted_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()
    batches = {}
    for r in _visible(request).order_by('-deleted_at', '-seq'):
        b = batches.setdefault(r.batch, {'batch': r.batch, 'summary': r.summary or r.label, 'when': r.deleted_at,
                                         'by': r.actor, 'count': 0, 'kind': r.kind})
        b['count'] += 1
    return render(request, 'recycle_bin.html', {'batches': list(batches.values()), 'keep_days': KEEP_DAYS})


urlpatterns = [
    path('recycle-bin/', recycle_bin, name='recycle_bin'),
    path('recycle-bin/restore/<str:batch>/', undo_restore, name='undo_restore'),
]
