from django.conf import settings
from django.db import models


class PayrollRunVersion(models.Model):
    """The figures of a payroll run at the moment it was approved, or just before it was reopened."""
    KIND_CHOICES = [('APPROVED', 'Approved'), ('REOPENED', 'Reopened')]
    run = models.ForeignKey('payroll_app.PayrollRun', on_delete=models.CASCADE, related_name='versions')
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    employees = models.PositiveIntegerField(default=0)
    total_gross = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_net = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    data = models.TextField(blank=True)                         # per-employee figures as JSON

    class Meta:
        app_label = 'payroll_app'
        ordering = ['run', 'number']
        constraints = [models.UniqueConstraint(fields=['run', 'number'], name='unique_run_version_number')]

    def __str__(self):
        return f'{self.run.month} v{self.number} ({self.kind})'
