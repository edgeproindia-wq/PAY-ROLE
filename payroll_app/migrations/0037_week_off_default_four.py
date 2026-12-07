from django.db import migrations, models


def set_defaults(apps, schema_editor):
    """Employees saved before the week-off setting existed follow the company calendar (which may be wrong).
    Give them 4 week-offs on Sunday; the owner can change any employee to 2 in Employee Master."""
    Employee = apps.get_model("payroll_app", "Employee")
    Employee.objects.filter(week_off_count="").update(week_off_count="4")
    Employee.objects.filter(week_off_weekday="").update(week_off_weekday="6")


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0036_employee_week_off"),
    ]

    operations = [
        migrations.AlterField(
            model_name="employee",
            name="week_off_count",
            field=models.CharField(
                blank=True, default="4", max_length=1, verbose_name="Week-offs per month",
                choices=[("", "Follow the company Working Calendar"), ("2", "2 week-offs a month"), ("4", "4 week-offs a month")],
                help_text="4 = the first four of the week-off day in a month. 2 = the 2nd and 4th. Blank = use the company Working Calendar.",
            ),
        ),
        migrations.RunPython(set_defaults, migrations.RunPython.noop),
    ]
