"""Sets the standard hours (used when no shift is assigned) of company EPRO to 10:00-20:00. Changes nothing else; going backwards does nothing."""
from django.db import migrations

from payroll_app import policy_hours_fix


def run(apps, schema_editor):
    for line in policy_hours_fix.apply(apps.get_model("payroll_app", "Company"), apps.get_model("payroll_app", "AttendancePolicy")):
        print("[standard hours] " + line)


class Migration(migrations.Migration):

    dependencies = [("payroll_app", "0050_fix_shift_times")]

    operations = [migrations.RunPython(run, migrations.RunPython.noop)]
