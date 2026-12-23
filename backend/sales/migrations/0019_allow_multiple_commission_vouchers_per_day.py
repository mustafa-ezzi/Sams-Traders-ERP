from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0018_commission_line_opening_balance"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="salesmancommissionpayment",
            name="unique_active_salesman_commission_voucher_per_day",
        ),
    ]
