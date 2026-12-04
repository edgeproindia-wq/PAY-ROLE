"""Recycle bin: a copy of every record a user deletes, so the delete can be undone."""
from django.conf import settings
from django.db import models


class DeletedRecord(models.Model):
    batch = models.CharField(max_length=36, db_index=True)           # one user action = one batch
    seq = models.PositiveIntegerField(default=0)                     # order the records were deleted in
    company = models.ForeignKey('payroll_app.Company', on_delete=models.CASCADE, null=True, blank=True,
                                related_name='deleted_records')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    model_label = models.CharField(max_length=100)
    object_pk = models.CharField(max_length=64)
    label = models.CharField(max_length=250, blank=True)
    summary = models.CharField(max_length=300, blank=True)           # what the user sees for the whole batch
    kind = models.CharField(max_length=6, default='DELETE')          # DELETE = record was removed, EDIT = old values of a changed record
    data = models.TextField()                                        # the record as JSON
    deleted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    restored_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'payroll_app'
        ordering = ['-deleted_at', 'batch', '-seq']
