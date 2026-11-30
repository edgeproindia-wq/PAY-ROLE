from django.db import migrations, models


def force_everyone_once(apps, schema_editor):
    """Agreed policy: every EXISTING account must set a new password at next login."""
    User = apps.get_model('payroll_app', 'User')
    User.objects.all().update(must_change_password=True)


class Migration(migrations.Migration):

    dependencies = [('payroll_app', '0020_biometric_pairing')]

    operations = [
        migrations.AddField('user', 'must_change_password', models.BooleanField(default=False)),
        migrations.AddField('company', 'company_code', models.CharField(blank=True, db_index=True, default='', max_length=20)),
        migrations.AlterField('user', 'role', models.CharField(
            choices=[('ADMIN', 'Admin'), ('COMPANY_OWNER', 'Company Owner'), ('EMPLOYEE', 'Employee'),
                     ('PAYROLL_ADMIN', 'Payroll Admin')], default='EMPLOYEE', max_length=20)),
        migrations.RunPython(force_everyone_once, migrations.RunPython.noop),
    ]
