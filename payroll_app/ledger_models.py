"""Manual employee ledgers: the client types rows like a spreadsheet. Nothing is created automatically.
Entries are never deleted: removing a row in the sheet marks it void, and every save is written to the audit log."""
from django.conf import settings
from django.db import models

DEFAULT_COLUMNS = [
    {'n': 'Basic', 't': 'E'}, {'n': 'HRA', 't': 'E'}, {'n': 'Conveyance', 't': 'E'}, {'n': 'Special Allowance', 't': 'E'},
    {'n': 'Allowance', 't': 'E'}, {'n': 'Bonus', 't': 'E'}, {'n': 'Overtime', 't': 'E'}, {'n': 'Reimbursement', 't': 'E'},
    {'n': 'PF', 't': 'D'}, {'n': 'ESI', 't': 'D'}, {'n': 'Prof. Tax', 't': 'D'}, {'n': 'TDS', 't': 'D'},
    {'n': 'Advance', 't': 'D'}, {'n': 'Loan EMI', 't': 'D'}, {'n': 'Other Deduction', 't': 'D'},
]


def default_columns():
    return [dict(c) for c in DEFAULT_COLUMNS]


class EmployeeLedger(models.Model):
    ACTIVE, CLOSED = 'ACTIVE', 'CLOSED'
    STATUS_CHOICES = [(ACTIVE, 'Active'), (CLOSED, 'Closed')]

    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='employee_ledgers')
    name = models.CharField(max_length=120)
    reference_no = models.CharField(max_length=40)
    financial_year = models.CharField(max_length=9, help_text='e.g. 2026-27')
    period = models.CharField(max_length=40, blank=True, help_text='Month or period, e.g. December 2026')
    description = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=6, choices=STATUS_CHOICES, default=ACTIVE)
    columns = models.JSONField(default=default_columns)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['company', 'reference_no'], name='unique_ledger_ref_per_company')]

    def __str__(self):
        return f'{self.reference_no} {self.name}'


class LedgerEntry(models.Model):
    ledger = models.ForeignKey(EmployeeLedger, on_delete=models.CASCADE, related_name='entries')
    employee = models.ForeignKey('payroll_app.Employee', null=True, blank=True, on_delete=models.SET_NULL, related_name='ledger_entries')
    emp_code = models.CharField(max_length=30, blank=True)
    emp_name = models.CharField(max_length=120, blank=True)
    entry_date = models.DateField(null=True, blank=True)
    effective_from = models.DateField(null=True, blank=True)
    emp_department = models.CharField(max_length=120, blank=True)
    emp_designation = models.CharField(max_length=120, blank=True)
    emp_branch = models.CharField(max_length=120, blank=True)
    joining_date = models.DateField(null=True, blank=True)
    reference = models.CharField(max_length=60, blank=True)
    remarks = models.CharField(max_length=200, blank=True)
    amounts = models.JSONField(default=dict)
    earnings = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    deductions = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    net = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    is_void = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['id']
