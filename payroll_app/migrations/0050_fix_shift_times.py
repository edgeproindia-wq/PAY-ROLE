"""Sets the First, Second and General shifts of company EPRO to the agreed timings. Changes nothing else; going backwards does nothing."""
from django.db import migrations

from payroll_app import shift_times_fix


def run(apps, schema_editor):
    for line in shift_times_fix.apply(apps.get_model("payroll_app", "Company"), apps.get_model("payroll_app", "Shift")):
        print("[shift times] " + line)


class Migration(migrations.Migration):

    dependencies = [("payroll_app", "0049_shift_allowance_fields")]

    operations = [migrations.RunPython(run, migrations.RunPython.noop)]
