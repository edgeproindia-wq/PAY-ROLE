"""Statutory limits that change by law, kept as dated rows so HR can add a new one without a code change."""
from django.db import models


class StatutoryRule(models.Model):
    KINDS = [
        ('PF_CEILING', 'PF wage ceiling (Rs per month)'), ('ESI_LIMIT', 'ESI gross wage limit (Rs per month)'),
        ('PF_EE_PCT', 'PF - employee contribution (% of PF wages)'), ('PF_ER_PCT', 'PF - employer contribution in total (% of PF wages)'),
        ('EPS_PCT', 'PF - part of the employer share that goes to EPS (% of PF wages)'), ('EDLI_PCT', 'EDLI contribution, employer (% of PF wages)'),
        ('EPF_ADM_PCT', 'EPF administration charge, employer (% of PF wages)'),
        ('ESI_EE_PCT', 'ESI - employee contribution (% of gross)'), ('ESI_ER_PCT', 'ESI - employer contribution (% of gross)'),
        ('DUE_PF', 'Due day of next month - PF'), ('DUE_ESI', 'Due day of next month - ESI'), ('DUE_PT', 'Due day of next month - Professional Tax'),
        ('DUE_TDS', 'Due day of next month - TDS'), ('DUE_LWF', 'Due day of next month - LWF'),
        ('GRAT_YEARS', 'Gratuity - years of service needed'), ('GRAT_DAYS', 'Gratuity - days of wages per year'), ('GRAT_DIV', 'Gratuity - divisor (days in a month)'),
        ('GRAT_CAP', 'Gratuity - maximum amount (Rs)'),
        ('BONUS_ELIG', 'Bonus - pay limit for eligibility (Rs per month)'), ('BONUS_CALC', 'Bonus - wage ceiling for calculation (Rs per month)'),
        ('BONUS_MINP', 'Bonus - minimum %'), ('BONUS_MAXP', 'Bonus - maximum %'),
    ]
    kind = models.CharField(max_length=12, choices=KINDS)
    effective_from = models.DateField(help_text='The rule applies from this day.')
    value = models.DecimalField(max_digits=12, decimal_places=2)
    note = models.CharField(max_length=200, blank=True, help_text='For example the notification number.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['kind', 'effective_from']
        constraints = [models.UniqueConstraint(fields=['kind', 'effective_from'], name='unique_statutory_rule_day')]

    def __str__(self):
        return f'{self.get_kind_display()} from {self.effective_from}: {self.value}'
