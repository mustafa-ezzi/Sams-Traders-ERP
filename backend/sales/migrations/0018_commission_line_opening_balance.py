import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0017_salesmancommissionpayment_paid_amount"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="salesmancommissionpaymentline",
            name="unique_active_commission_line_per_invoice",
        ),
        migrations.AlterField(
            model_name="salesmancommissionpaymentline",
            name="sales_invoice",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="salesman_commission_payment_lines",
                to="sales.salesinvoice",
            ),
        ),
        migrations.AddField(
            model_name="salesmancommissionpaymentline",
            name="receipt_line",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="salesman_commission_payment_lines",
                to="sales.salesbankreceiptline",
            ),
        ),
        migrations.AddConstraint(
            model_name="salesmancommissionpaymentline",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("deleted_at__isnull", True),
                    ("sales_invoice__isnull", False),
                ),
                fields=("payment", "sales_invoice"),
                name="unique_active_commission_line_per_invoice",
            ),
        ),
        migrations.AddConstraint(
            model_name="salesmancommissionpaymentline",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("deleted_at__isnull", True),
                    ("receipt_line__isnull", False),
                ),
                fields=("payment", "receipt_line"),
                name="unique_active_commission_line_per_receipt_line",
            ),
        ),
        migrations.AddConstraint(
            model_name="salesmancommissionpaymentline",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(
                        ("receipt_line__isnull", True),
                        ("sales_invoice__isnull", False),
                    )
                    | models.Q(
                        ("receipt_line__isnull", False),
                        ("sales_invoice__isnull", True),
                    )
                ),
                name="commission_line_invoice_xor_receipt",
            ),
        ),
    ]
