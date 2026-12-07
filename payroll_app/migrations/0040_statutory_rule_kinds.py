from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0039_payroll_run_version"),
    ]

    operations = [
        migrations.AlterField(
            model_name="statutoryrule",
            name="kind",
            field=models.CharField(
                max_length=12,
                choices=[
                    ("PF_CEILING", "PF wage ceiling (Rs per month)"), ("ESI_LIMIT", "ESI gross wage limit (Rs per month)"),
                    ("PF_EE_PCT", "PF - employee contribution (% of PF wages)"), ("PF_ER_PCT", "PF - employer contribution in total (% of PF wages)"),
                    ("EPS_PCT", "PF - part of the employer share that goes to EPS (% of PF wages)"), ("EDLI_PCT", "EDLI contribution, employer (% of PF wages)"),
                    ("EPF_ADM_PCT", "EPF administration charge, employer (% of PF wages)"),
                    ("ESI_EE_PCT", "ESI - employee contribution (% of gross)"), ("ESI_ER_PCT", "ESI - employer contribution (% of gross)"),
                ],
            ),
        ),
    ]
