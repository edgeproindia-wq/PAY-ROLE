"""Employee self-service: bank change requests and payroll queries."""
from django.conf import settings
from django.db import models


class BankChangeRequest(models.Model):
    STATUS_CHOICES = [('PENDING', 'Pending'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected')]
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='bank_change_requests')
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    bank_name = models.CharField(max_length=120)
    account_holder_name = models.CharField(max_length=150)
    bank_account_no = models.CharField(max_length=30)
    ifsc_code = models.CharField(max_length=11)
    bank_branch = models.CharField(max_length=150, blank=True)
    account_type = models.CharField(max_length=10, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    comment = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']


class PayrollQuery(models.Model):
    CATEGORY_CHOICES = [('PAYSLIP', 'Payslip'), ('SALARY', 'Salary or structure'), ('TAX', 'Tax or TDS'), ('PF', 'PF, ESI or statutory'),
                        ('LEAVE', 'Leave or attendance pay'), ('BANK', 'Bank or payment'), ('OTHER', 'Other')]
    STATUS_CHOICES = [('OPEN', 'Open'), ('ANSWERED', 'Answered'), ('CLOSED', 'Closed')]
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='payroll_queries')
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default='OTHER')
    subject = models.CharField(max_length=150)
    message = models.TextField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='OPEN')
    reply = models.TextField(blank=True)
    replied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-created_at']
