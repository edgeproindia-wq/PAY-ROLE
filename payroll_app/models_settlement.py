"""Full and final settlement: the settlement, its line items, and the payment history."""
from decimal import Decimal

from django.conf import settings
from django.db import models


class FinalSettlement(models.Model):
    STATUS_CHOICES = [('DRAFT', 'Draft'), ('APPROVED', 'Approved'), ('PAID', 'Settled')]
    EXIT_CHOICES = [('RESIGNED', 'Resigned'), ('TERMINATED', 'Terminated by the company'), ('RETIRED', 'Retired / contract ended')]
    NOTICE_CHOICES = [('RECOVER', 'Recover the short notice from the employee'), ('PAY', 'Company pays notice pay'), ('WAIVE', 'Waive the notice shortfall')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='final_settlements')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='final_settlements')
    last_working_day = models.DateField()
    resignation_date = models.DateField(null=True, blank=True)
    exit_type = models.CharField(max_length=12, choices=EXIT_CHOICES, default='RESIGNED')
    notice_days_required = models.PositiveSmallIntegerField(default=30)
    notice_mode = models.CharField(max_length=8, choices=NOTICE_CHOICES, default='RECOVER')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='DRAFT')
    salary_from = models.DateField(null=True, blank=True, help_text='First month whose salary is paid in this settlement')
    total_earnings = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    previous_employee_status = models.CharField(max_length=20, blank=True)
    closed_loans = models.CharField(max_length=200, blank=True, help_text='Ids of loans closed by this settlement')
    notes = models.CharField(max_length=255, blank=True)
    reopen_reason = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']

    @property
    def paid_total(self):
        return sum((p.amount for p in self.payments.all()), Decimal('0.00'))

    @property
    def due_total(self):
        return abs(self.net_amount)

    @property
    def direction(self):
        return 'Payable to the employee' if self.net_amount >= 0 else 'Recoverable from the employee'


class SettlementItem(models.Model):
    KIND_CHOICES = [('E', 'Earning'), ('D', 'Deduction')]
    settlement = models.ForeignKey(FinalSettlement, on_delete=models.CASCADE, related_name='items')
    kind = models.CharField(max_length=1, choices=KIND_CHOICES)
    code = models.CharField(max_length=30)
    label = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    note = models.CharField(max_length=300, blank=True)
    manual = models.BooleanField(default=False)
    overridden = models.BooleanField(default=False)
    sort = models.PositiveSmallIntegerField(default=50)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['kind', 'sort', 'id']


class SettlementPayment(models.Model):
    MODE_CHOICES = [('BANK', 'Bank transfer'), ('CHEQUE', 'Cheque'), ('CASH', 'Cash'), ('OTHER', 'Other')]
    settlement = models.ForeignKey(FinalSettlement, on_delete=models.CASCADE, related_name='payments')
    paid_on = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    mode = models.CharField(max_length=8, choices=MODE_CHOICES, default='BANK')
    reference = models.CharField(max_length=60, blank=True)
    note = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['paid_on', 'id']
