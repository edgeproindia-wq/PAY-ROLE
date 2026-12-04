from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0034_recycle_bin"),
    ]

    operations = [
        migrations.AddField(
            model_name="deletedrecord",
            name="kind",
            field=models.CharField(default="DELETE", max_length=6),
        ),
    ]
