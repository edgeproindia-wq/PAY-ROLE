from django.db import migrations


class Migration(migrations.Migration):
    """Joins the two migration branches: credentials (0021) and statutory rules (0022)."""

    dependencies = [
        ('payroll_app', '0021_credentials'),
        ('payroll_app', '0022_statutory_rules'),
    ]

    operations = []
