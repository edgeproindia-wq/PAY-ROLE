"""Advanced payroll: variable pay / incentives, CTC offers, API keys."""
from decimal import Decimal

from django.conf import settings
from django.db import models


class VariablePay(models.Model):
    KIND_CHOICES = [('INCENTIVE', 'Performance incentive'), ('COMMISSION', 'Commission'), ('BONUS', 'Bonus')]
    STATUS_CHOICES = [('PENDING', 'Waiting for approval'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='variable_pays')
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default='INCENTIVE')
    pay_month = models.DateField(help_text='First day of the month it is paid with')
    target = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    achieved = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    taxable = models.BooleanField(default=True)
    note = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    paid_in_run = models.ForeignKey('payroll_app.PayrollRun', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-pay_month', '-created_at']

    @property
    def achievement_pct(self):
        return (self.achieved * 100 / self.target).quantize(Decimal('0.1')) if self.target else None


class CtcOffer(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    candidate = models.CharField(max_length=150)
    annual_ctc = models.DecimalField(max_digits=12, decimal_places=2)
    basic = models.DecimalField(max_digits=10, decimal_places=2)
    hra = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    conveyance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    special_allowance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    employer_pf = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    employer_esi = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']


class ApiKey(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='api_keys')
    name = models.CharField(max_length=80)
    prefix = models.CharField(max_length=12)
    key_hash = models.CharField(max_length=64, unique=True)
    can_write = models.BooleanField(default=False, help_text='May push attendance')
    active = models.BooleanField(default=True)
    last_used = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']
