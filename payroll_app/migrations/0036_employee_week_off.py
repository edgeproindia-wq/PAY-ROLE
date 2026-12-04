from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("payroll_app", "0035_recycle_bin_kind"),
    ]

    operations = [
        migrations.AddField(
            model_name="employee",
            name="week_off_count",
            field=models.CharField(
                blank=True, default="", max_length=1, verbose_name="Week-offs per month",
                choices=[("", "Follow the company Working Calendar"), ("2", "2 week-offs a month"), ("4", "4 week-offs a month")],
                help_text="4 = the first four of the week-off day in a month. 2 = the 2nd and 4th. Blank = use the company Working Calendar.",
            ),
        ),
        migrations.AddField(
            model_name="employee",
            name="week_off_weekday",
            field=models.CharField(
                blank=True, default="6", max_length=1, verbose_name="Week-off day",
                choices=[("6", "Sunday"), ("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"), ("4", "Friday"), ("5", "Saturday")],
                help_text="Used only when week-offs per month is 2 or 4.",
            ),
        ),
    ]
