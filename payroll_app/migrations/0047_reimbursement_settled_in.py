from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0046_leave_ledger_payroll_details"),
    ]

    operations = [
        migrations.AddField(
            model_name="reimbursement",
            name="settled_in",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="payroll_app.finalsettlement",
            ),
        ),
    ]
