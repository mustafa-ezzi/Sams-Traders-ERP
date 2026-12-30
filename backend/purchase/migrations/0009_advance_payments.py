from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):
    dependencies = [
        ("purchase", "0008_money_four_decimal_places"),
    ]

    operations = [
        migrations.AlterField(
            model_name="purchasebankpaymentline",
            name="payment_against",
            field=models.CharField(
                choices=[
                    ("INVOICE", "Invoice"),
                    ("OPENING_BALANCE", "Opening Balance"),
                    ("ADVANCE", "Advance"),
                ],
                default="INVOICE",
                max_length=30,
            ),
        ),
        migrations.CreateModel(
            name="PurchaseAdvanceAllocation",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("tenant_id", models.CharField(max_length=50)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                (
                    "amount",
                    models.DecimalField(decimal_places=4, default=0, max_digits=14),
                ),
                (
                    "payment_line",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="advance_allocations",
                        to="purchase.purchasebankpaymentline",
                    ),
                ),
                (
                    "purchase_invoice",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="advance_allocations",
                        to="purchase.purchaseinvoice",
                    ),
                ),
            ],
            options={
                "ordering": ["created_at"],
            },
        ),
    ]
