"""Attendance & leave control: rules, shift allowance, regularisation / work-from-home requests,
monthly lock, leave policy (accrual, carry forward) and leave encashment. Everything belongs to one company."""
from django.conf import settings
from django.db import models


class AttendancePolicy(models.Model):
    company = models.OneToOneField('payroll_app.Company', on_delete=models.CASCADE, related_name='attendance_policy')
    standard_start = models.TimeField(default='09:30', help_text='Used for employees who have no shift assigned')
    standard_end = models.TimeField(default='18:30')
    break_minutes = models.PositiveSmallIntegerField(default=60)
    late_grace_minutes = models.PositiveSmallIntegerField(default=10)
    early_grace_minutes = models.PositiveSmallIntegerField(default=10)
    ot_enabled = models.BooleanField(default=False, help_text='Pay overtime in payroll')
    ot_min_minutes = models.PositiveSmallIntegerField(default=30, help_text='A day counts only if overtime is at least this long')
    ot_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=1)
    ot_hours_per_day = models.DecimalField(max_digits=4, decimal_places=1, default=8, help_text='Hours that make one day of pay')
    ot_cap_hours = models.PositiveSmallIntegerField(default=0, help_text='Maximum overtime hours paid in a month (0 = no limit)')
    ot_approval_required = models.BooleanField(default=True, help_text='Overtime is paid only after HR approves it')

    def __str__(self):
        return f'Attendance rules - {self.company}'


class ShiftAllowance(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    shift = models.OneToOneField('payroll_app.Shift', on_delete=models.CASCADE, related_name='allowance')
    amount_per_day = models.DecimalField(max_digits=8, decimal_places=2, default=0)


class AttendanceRequest(models.Model):
    KIND_CHOICES = [('REGULARISE', 'Regularisation'), ('MISSING_PUNCH', 'Missing punch'), ('WFH', 'Work from home')]
    STATUS_CHOICES = [('PENDING', 'Pending'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='attendance_requests')
    kind = models.CharField(max_length=14, choices=KIND_CHOICES)
    date = models.DateField()
    check_in = models.TimeField(null=True, blank=True)
    check_out = models.TimeField(null=True, blank=True)
    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    comment = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AttendanceLock(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    locked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    locked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['company', 'year', 'month'], name='one_attendance_lock_per_month')]
        ordering = ['-year', '-month']


class LeavePolicy(models.Model):
    ACCRUAL_CHOICES = [('YEARLY', 'All days at the start of the year'), ('MONTHLY', 'A twelfth every month')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    leave_type = models.CharField(max_length=10)
    annual_days = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    accrual = models.CharField(max_length=8, choices=ACCRUAL_CHOICES, default='YEARLY')
    carry_forward_max = models.DecimalField(max_digits=5, decimal_places=1, default=0, help_text='Unused days carried to next year (0 = none)')
    encashable = models.BooleanField(default=False)
    max_encash_days = models.DecimalField(max_digits=5, decimal_places=1, default=0, help_text='Most days that can be encashed in a year')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['company', 'leave_type'], name='one_leave_policy_per_type')]
        ordering = ['leave_type']


class LeaveEncashment(models.Model):
    STATUS_CHOICES = [('PENDING', 'Pending'), ('APPROVED', 'Approved (paid in next payroll)'), ('REJECTED', 'Rejected'), ('PAID', 'Paid')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='leave_encashments')
    leave_type = models.CharField(max_length=10)
    days = models.DecimalField(max_digits=5, decimal_places=1)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    year = models.PositiveSmallIntegerField()
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    paid_in_run = models.ForeignKey('payroll_app.PayrollRun', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
