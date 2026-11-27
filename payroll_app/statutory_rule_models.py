"""Statutory limits that change by law, kept as dated rows so HR can add a new one without a code change."""
from django.db import models


class StatutoryRule(models.Model):
    KINDS = [('PF_CEILING', 'PF wage ceiling (Rs per month)'), ('ESI_LIMIT', 'ESI gross wage limit (Rs per month)')]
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
