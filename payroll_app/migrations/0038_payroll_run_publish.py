from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0037_week_off_default_four"),
    ]

    operations = [
        migrations.AddField(
            model_name="payrollrun",
            name="payslips_published",
            field=models.BooleanField(
                default=True,
                help_text="Employees see the payslips of a released run only while this is on. Release switches it off; Publish switches it on.",
            ),
        ),
        migrations.AddField(
            model_name="payrollrun",
            name="published_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
