"""Run this month's payroll from a salary template page: pick the employees, press the button. Only the ticked employees are processed.
It uses the same payroll engine as Payroll Processing (build_run_lines). A released or locked run is never changed."""
import datetime

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone

from .audit import log_action
from .models import Company, Employee, PayrollRun, SalaryStructure
from .payroll_engine import build_run_lines, parse_month, release_claims
from .permissions import company_owner_required
from .salary_mgmt_models import SalaryTemplate


def _month_label(text):
    period = parse_month(text or '')
    return period[0].strftime('%B %Y') if period else timezone.localdate().strftime('%B %Y')


@company_owner_required
def template_run(request, pk):
    company = request.user.company
    template = get_object_or_404(SalaryTemplate, pk=pk, company=company)
    month = _month_label(request.POST.get('month') or request.GET.get('month'))
    period = parse_month(month)
    structured = set(SalaryStructure.objects.filter(employee__company=company).values_list('employee_id', flat=True))
    used = set(template.assignments.filter(employee__company=company).values_list('employee_id', flat=True))
    emps = Employee.objects.filter(company=company, employment_status='ACTIVE').order_by('employee_code')
    if period:
        emps = emps.filter(Q(date_of_joining__isnull=True) | Q(date_of_joining__lte=period[1]))
    run = PayrollRun.objects.filter(company=company, month__iexact=month).first()
    if request.method == 'POST':
        ids = {int(x) for x in request.POST.getlist('emp') if x.isdigit()}
        chosen = list(emps.filter(pk__in=ids))
        if not chosen:
            messages.error(request, 'Tick at least one employee. Nothing was processed.')
        elif run is not None and (run.status == 'RELEASED' or run.is_locked):
            messages.error(request, f"'{month}' is {'locked' if run.is_locked else 'released'}, so it cannot be changed. Nothing was processed.")
        else:
            with transaction.atomic():
                Company.objects.select_for_update().get(pk=company.pk)
                run = PayrollRun.objects.filter(company=company, month__iexact=month).first()
                if run is None:
                    run = PayrollRun.objects.create(company=company, month=month, created_by=request.user)
                elif run.status == 'RELEASED' or run.is_locked:
                    messages.error(request, f"'{month}' changed in the meantime. Nothing was processed.")
                    return redirect('sm_template_run', pk=template.pk)
                release_claims(run, Employee.objects.filter(pk__in=[e.pk for e in chosen]))
                created, skipped = build_run_lines(run, chosen)
                if run.status != 'DRAFT':
                    run.status = 'DRAFT'
                    run.save(update_fields=['status'])
            log_action(request, 'PROCESS_PAYROLL', run, details=f'Payroll for {month} processed from template "{template.name}": {created} employee(s), {len(skipped)} skipped')
            messages.success(request, f"Payroll for {month}: {created} employee(s) processed.")
            if skipped:
                messages.warning(request, 'Left out (no salary structure for this month): ' + ', '.join(e.employee_code for e in skipped[:15]))
            return redirect('payroll_run_detail', pk=run.pk)
    rows = [{'pk': e.pk, 'code': e.employee_code, 'name': e.full_name, 'dept': e.department or '', 'has': e.pk in structured, 'used': e.pk in used}
            for e in emps[:1500]]
    ctx = {'template': template, 'month': month, 'rows': rows, 'run': run, 'blocked': bool(run and (run.status == 'RELEASED' or run.is_locked)),
           'used_count': sum(1 for r in rows if r['used'] and r['has']), 'ready_count': sum(1 for r in rows if r['has']), 'ticked': {int(x) for x in request.POST.getlist('emp') if x.isdigit()}}
    return render(request, 'salary_mgmt/template_run.html', ctx)


urlpatterns = [path('salary/templates/<int:pk>/run/', template_run, name='sm_template_run')]
