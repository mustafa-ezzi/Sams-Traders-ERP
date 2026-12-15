from decimal import Decimal

from django.db import migrations, models


def backfill_paid_amount(apps, schema_editor):
    SalesmanCommissionPayment = apps.get_model("sales", "SalesmanCommissionPayment")
    for payment in SalesmanCommissionPayment.objects.filter(
        deleted_at__isnull=True,
        payment_account_id__isnull=False,
    ):
        SalesmanCommissionPayment.objects.filter(pk=payment.pk).update(
            paid_amount=payment.payment or Decimal("0.00")
        )


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0016_commission_voucher_paid_date"),
    ]

    operations = [
        migrations.AddField(
            model_name="salesmancommissionpayment",
            name="paid_amount",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=12),
        ),
        migrations.RunPython(backfill_paid_amount, noop),
    ]
