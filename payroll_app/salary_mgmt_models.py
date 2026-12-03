"""Salary structure management: component master, salary templates, and the record of each CTC assignment."""
from django.conf import settings
from django.db import models

CALC_CHOICES = [
    ('FIXED', 'Fixed amount'), ('PERCENT_BASIC', '% of Basic'), ('PERCENT_CTC', '% of monthly CTC'),
    ('PERCENT_GROSS', '% of Gross'), ('FORMULA', 'Formula'), ('BALANCE', 'Balance (what is left of Gross)'),
    ('AUTO', 'Calculated by payroll'),
]


class SalaryComponent(models.Model):
    EARNING, DEDUCTION, EMPLOYER = 'EARNING', 'DEDUCTION', 'EMPLOYER'
    KIND_CHOICES = [(EARNING, 'Earning'), (DEDUCTION, 'Deduction'), (EMPLOYER, 'Employer contribution')]
    FIXED, VARIABLE = 'FIXED', 'VARIABLE'
    NATURE_CHOICES = [(FIXED, 'Fixed (same every month)'), (VARIABLE, 'Variable (paid when earned)')]

    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='salary_components')
    code = models.CharField(max_length=20, help_text='Short name used in formulas, e.g. HRA. Capital letters, digits and _')
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=EARNING)
    nature = models.CharField(max_length=8, choices=NATURE_CHOICES, default=FIXED)
    calc_type = models.CharField(max_length=14, choices=CALC_CHOICES, default='FIXED')
    value = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text='Amount, or the percentage for % types')
    formula = models.CharField(max_length=200, blank=True, help_text='e.g. BASIC * 0.5 + 500. Use component codes, BASIC, GROSS, CTC')
    taxable = models.BooleanField(default=True)
    is_system = models.BooleanField(default=False, help_text='Part of the standard set; can be switched off but not deleted')
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=100)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['kind', 'sort_order', 'name']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='unique_salary_component_code')]

    def __str__(self):
        return self.name


class SalaryTemplate(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='salary_templates')
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=300, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['company', 'name'], name='unique_salary_template_name')]

    def __str__(self):
        return self.name


class SalaryTemplateLine(models.Model):
    template = models.ForeignKey(SalaryTemplate, on_delete=models.CASCADE, related_name='lines')
    component = models.ForeignKey(SalaryComponent, on_delete=models.PROTECT, related_name='template_lines')
    calc_type = models.CharField(max_length=14, choices=CALC_CHOICES, default='FIXED')
    value = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    formula = models.CharField(max_length=200, blank=True)
    sort_order = models.PositiveIntegerField(default=100)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['sort_order', 'id']
        constraints = [models.UniqueConstraint(fields=['template', 'component'], name='one_line_per_component_in_template')]


class SalaryAssignment(models.Model):
    """The CTC an employee was given, with the template used and the date it starts."""
    employee = models.ForeignKey('payroll_app.Employee', on_delete=models.CASCADE, related_name='salary_assignments')
    template = models.ForeignKey(SalaryTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name='assignments')
    effective_from = models.DateField()
    ctc_monthly = models.DecimalField(max_digits=14, decimal_places=2)
    gross_monthly = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    employer_monthly = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    note = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-effective_from']
        constraints = [models.UniqueConstraint(fields=['employee', 'effective_from'], name='one_assignment_per_employee_per_date')]
