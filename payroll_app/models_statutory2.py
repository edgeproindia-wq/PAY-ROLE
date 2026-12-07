"""Statutory compliance phases 2-8: profiles, challans, state-wise dated rates, tax-year rules."""
import json
from decimal import Decimal

from django.db import models


class CompanyStatutory(models.Model):
    company = models.OneToOneField('payroll_app.Company', on_delete=models.CASCADE, related_name='statutory_profile')
    state = models.CharField('Registered state', max_length=40, blank=True)
    pf_code = models.CharField('PF establishment code', max_length=30, blank=True)
    esi_code = models.CharField('ESI code', max_length=30, blank=True)
    pt_reg_no = models.CharField('PT registration no.', max_length=30, blank=True)
    lwf_reg_no = models.CharField('LWF registration no.', max_length=30, blank=True)
    tan = models.CharField('TAN', max_length=10, blank=True)
    lwf_applicable = models.BooleanField(default=False)

    class Meta:
        app_label = 'payroll_app'


class EmployeeStatutory(models.Model):
    CATEGORY_CHOICES = [('', 'Not set'), ('UNSKILLED', 'Unskilled'), ('SEMISKILLED', 'Semi-skilled'), ('SKILLED', 'Skilled'), ('HIGHSKILLED', 'Highly skilled')]
    employee = models.OneToOneField('payroll_app.Employee', on_delete=models.CASCADE, related_name='statutory_profile')
    uan = models.CharField('UAN', max_length=12, blank=True)
    esi_ip = models.CharField('ESI IP number', max_length=17, blank=True)
    state = models.CharField('Work state (blank = company state)', max_length=40, blank=True)
    skill_category = models.CharField(max_length=12, choices=CATEGORY_CHOICES, blank=True)
    zone = models.CharField('Minimum wage zone / area', max_length=20, blank=True)

    class Meta:
        app_label = 'payroll_app'


class StatutoryChallan(models.Model):
    KIND_CHOICES = [('PF', 'PF (ECR challan)'), ('ESI', 'ESI'), ('PT', 'Professional Tax'), ('TDS', 'TDS'), ('LWF', 'Labour Welfare Fund')]
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='statutory_challans')
    kind = models.CharField(max_length=4, choices=KIND_CHOICES)
    month = models.DateField(help_text='First day of the wage month')
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid_on = models.DateField(null=True, blank=True)
    reference = models.CharField('Challan / TRRN / CRN no.', max_length=60, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-month', 'kind']
        constraints = [models.UniqueConstraint(fields=['company', 'kind', 'month'], name='unique_challan_company_kind_month')]


class StatePTSlab(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='state_pt_slabs')
    state = models.CharField(max_length=40)
    effective_from = models.DateField()
    min_gross = models.DecimalField(max_digits=10, decimal_places=2)
    max_gross = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    feb_amount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['state', '-effective_from', 'min_gross']


class LWFRate(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='lwf_rates')
    state = models.CharField(max_length=40)
    effective_from = models.DateField()
    employee_amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    employer_amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    months = models.CharField('Months it is paid (numbers)', max_length=40, default='6,12', help_text='e.g. 6,12 or 12')

    class Meta:
        app_label = 'payroll_app'
        ordering = ['state', '-effective_from']

    def month_numbers(self):
        return {int(x) for x in self.months.replace(' ', '').split(',') if x.isdigit()}


class MinimumWage(models.Model):
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, related_name='minimum_wages')
    state = models.CharField(max_length=40)
    category = models.CharField(max_length=12, choices=EmployeeStatutory.CATEGORY_CHOICES[1:])
    zone = models.CharField('Zone / area (blank = every zone)', max_length=20, blank=True)
    effective_from = models.DateField()
    monthly_amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['state', 'category', '-effective_from']


class TaxYearRule(models.Model):
    """Income-tax rules for one tax year (new regime). A row here replaces the built-in table for that year."""
    tax_year = models.CharField(max_length=7, unique=True, help_text='e.g. 2027-28')
    standard_deduction = models.DecimalField(max_digits=10, decimal_places=2)
    rebate_limit = models.DecimalField(max_digits=12, decimal_places=2)
    cess_percent = models.DecimalField(max_digits=5, decimal_places=2, default=4)
    slabs = models.TextField(help_text='One per line: upper limit:rate%  (last line  :rate%  for no upper limit)')
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['tax_year']

    @staticmethod
    def parse_slabs(text):
        out = []
        for raw in (text or '').replace(',', '\n').splitlines():
            raw = raw.strip()
            if not raw:
                continue
            upper, _, rate = raw.partition(':')
            upper = upper.strip().replace(' ', '')
            out.append((Decimal(upper) if upper else None, Decimal(rate.strip().rstrip('%')) / 100))
        if not out or out[-1][0] is not None or any(u is None for u, _ in out[:-1]):
            raise ValueError('The last slab must have no upper limit and the others must have one.')
        return out

    def as_rules(self):
        return {'standard_deduction': Decimal(self.standard_deduction), 'slabs': self.parse_slabs(self.slabs),
                'rebate_limit': Decimal(self.rebate_limit), 'cess': Decimal(self.cess_percent) / 100}
