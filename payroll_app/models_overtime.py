from django.conf import settings
from django.db import models


class OvertimeClaim(models.Model):
    """One employee's overtime for one payroll month. Paid in payroll only after HR approves it."""
    STATUS = [('PENDING', 'Waiting for approval'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='overtime_claims')
    month_start = models.DateField()
    hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    rate = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text='Pay for one overtime hour')
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=STATUS, default='PENDING')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    paid_in_run = models.ForeignKey('payroll_app.PayrollRun', null=True, blank=True, on_delete=models.SET_NULL, related_name='overtime_claims')

    class Meta:
        unique_together = (('employee', 'month_start'),)
        ordering = ['employee__employee_code']

    def __str__(self):
        return f'{self.employee} {self.month_start:%b %Y} {self.hours}h'
