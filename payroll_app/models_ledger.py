"""Leave ledger (credits, usage, encashment, carry-forward) and payroll detail rows (one row per pay head per payroll line)."""
from django.conf import settings
from django.db import models


class LeaveLedgerEntry(models.Model):
    KIND_CHOICES = [('OPENING', 'Opening balance'), ('CREDIT', 'Leave credit'), ('CARRY', 'Carried forward'), ('USED', 'Leave taken'),
                    ('ENCASH', 'Encashed'), ('ADJUST', 'Adjustment')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='leave_ledger')
    leave_type = models.CharField(max_length=10)
    year = models.PositiveSmallIntegerField()
    entry_date = models.DateField()
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    days = models.DecimalField(max_digits=6, decimal_places=1, help_text='Plus adds to the balance, minus uses it')
    source = models.CharField(max_length=20, blank=True, help_text='LR:id for a leave request, EN:id for an encashment')
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['entry_date', 'id']
        indexes = [models.Index(fields=['employee', 'year'], name='leaveledger_emp_year')]


class PayrollDetail(models.Model):
    KIND_CHOICES = [('E', 'Earning'), ('D', 'Deduction')]
    line = models.ForeignKey('payroll_app.PayrollRunLine', on_delete=models.CASCADE, related_name='details')
    kind = models.CharField(max_length=1, choices=KIND_CHOICES)
    code = models.CharField(max_length=30)
    label = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    sort = models.PositiveSmallIntegerField(default=50)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['kind', 'sort', 'id']
        indexes = [models.Index(fields=['line', 'kind'], name='paydetail_line_kind')]
