"""Company and organisation set-up: branches, departments, designations, cost centres, projects, financial years,
and which of them each employee is allocated to. Everything belongs to one company."""
from django.db import models


class _Base(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='+')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Branch(_Base):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    address = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    pincode = models.CharField(max_length=10, blank=True)
    is_head_office = models.BooleanField(default=False)

    class Meta:
        ordering = ['-is_head_office', 'name']
        constraints = [models.UniqueConstraint(fields=['company', 'name'], name='unique_branch_name_per_company')]

    def __str__(self):
        return self.name


class Department(_Base):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    head_name = models.CharField(max_length=120, blank=True)
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name='departments')

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['company', 'name'], name='unique_department_name_per_company')]

    def __str__(self):
        return self.name


class Designation(_Base):
    name = models.CharField(max_length=120)
    job_role = models.CharField(max_length=200, blank=True)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='designations')
    grade = models.CharField(max_length=30, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['company', 'name'], name='unique_designation_name_per_company')]

    def __str__(self):
        return self.name


class CostCentre(_Base):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ['code']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='unique_costcentre_code_per_company')]

    def __str__(self):
        return f'{self.code} - {self.name}'


class Project(_Base):
    STATUS_CHOICES = [('ACTIVE', 'Active'), ('ON_HOLD', 'On hold'), ('COMPLETED', 'Completed')]
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=150)
    cost_centre = models.ForeignKey(CostCentre, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='ACTIVE')

    class Meta:
        ordering = ['code']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='unique_project_code_per_company')]

    def __str__(self):
        return f'{self.code} - {self.name}'


class FinancialYear(_Base):
    label = models.CharField(max_length=9, help_text='e.g. 2026-27')
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)
    is_locked = models.BooleanField(default=False)

    class Meta:
        ordering = ['-start_date']
        constraints = [models.UniqueConstraint(fields=['company', 'label'], name='unique_fy_label_per_company')]

    def __str__(self):
        return self.label


class EmployeeAllocation(models.Model):
    employee = models.OneToOneField('payroll_app.Employee', on_delete=models.CASCADE, related_name='org_allocation')
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    designation = models.ForeignKey(Designation, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    cost_centre = models.ForeignKey(CostCentre, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)
