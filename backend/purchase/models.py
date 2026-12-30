from django.db import models

from accounts.models import Account
from common.models import BaseModel
from inventory.models import PartyOpeningBalance, Product, RawMaterial, Supplier, Unit, Warehouse


class PurchaseInvoice(BaseModel):
    invoice_number = models.CharField(max_length=50)
    date = models.DateField()
    due_date = models.DateField(null=True, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="purchase_invoices")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="purchase_invoices")
    remarks = models.TextField(blank=True, default="")
    invoice_discount = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    gross_amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    net_amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "invoice_number"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_purchase_invoice_number_per_tenant",
            )
        ]
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return self.invoice_number


class PurchaseInvoiceLine(BaseModel):
    ITEM_TYPE_CHOICES = [
        ("RAW_MATERIAL", "Raw Material"),
        ("FINISHED_GOOD", "Finished Good"),
    ]

    invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    item_type = models.CharField(
        max_length=20,
        choices=ITEM_TYPE_CHOICES,
        default="FINISHED_GOOD",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="purchase_invoice_lines",
        null=True,
        blank=True,
    )
    raw_material = models.ForeignKey(
        RawMaterial,
        on_delete=models.PROTECT,
        related_name="purchase_invoice_lines",
        null=True,
        blank=True,
    )
    uom = models.ForeignKey(Unit, on_delete=models.PROTECT, null=True, blank=True)
    quantity = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    rate = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    discount = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    total_amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        item_name = self.raw_material.name if self.raw_material_id else self.product.name
        return f"{self.invoice.invoice_number} - {item_name}"


class PurchaseReturn(BaseModel):
    return_number = models.CharField(max_length=50)
    date = models.DateField()
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchase_returns",
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.PROTECT,
        related_name="returns",
    )
    remarks = models.TextField(blank=True, default="")
    gross_amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "return_number"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_purchase_return_number_per_tenant",
            )
        ]
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return self.return_number


class PurchaseReturnLine(BaseModel):
    purchase_return = models.ForeignKey(
        PurchaseReturn,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    purchase_invoice_line = models.ForeignKey(
        PurchaseInvoiceLine,
        on_delete=models.PROTECT,
        related_name="return_lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="purchase_return_lines",
    )
    quantity = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    rate = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.purchase_return.return_number} - {self.product.name}"


class PurchaseBankPayment(BaseModel):
    payment_number = models.CharField(max_length=50)
    date = models.DateField()
    bank_account = models.ForeignKey(
        Account,
        on_delete=models.PROTECT,
        related_name="purchase_bank_payments",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    remarks = models.TextField(blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "payment_number"],
                condition=models.Q(deleted_at__isnull=True),
                name="unique_active_purchase_bank_payment_number_per_tenant",
            )
        ]
        ordering = ["-date", "-created_at"]

    def __str__(self):
        return self.payment_number

    @property
    def supplier(self):
        """Compatibility shim: supplier lives on payment lines after multi-line refactor."""
        line = (
            self.lines.filter(deleted_at__isnull=True)
            .select_related("supplier")
            .first()
        )
        return line.supplier if line else None

    @property
    def purchase_invoice(self):
        """Compatibility shim: invoice lives on payment lines after multi-line refactor."""
        line = (
            self.lines.filter(deleted_at__isnull=True)
            .select_related("purchase_invoice")
            .first()
        )
        return line.purchase_invoice if line else None


class PurchaseBankPaymentLine(BaseModel):
    class PaymentAgainst(models.TextChoices):
        INVOICE = "INVOICE", "Invoice"
        OPENING_BALANCE = "OPENING_BALANCE", "Opening Balance"
        ADVANCE = "ADVANCE", "Advance"

    payment = models.ForeignKey(
        PurchaseBankPayment,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchase_bank_payment_lines",
    )
    payment_against = models.CharField(
        max_length=30,
        choices=PaymentAgainst.choices,
        default=PaymentAgainst.INVOICE,
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="bank_payment_lines",
    )
    party_opening_balance = models.ForeignKey(
        PartyOpeningBalance,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_bank_payment_lines",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        invoice_number = (
            self.purchase_invoice.invoice_number if self.purchase_invoice_id else "Advance"
        )
        return f"{self.payment.payment_number} - {invoice_number}"


class PurchaseAdvanceAllocation(BaseModel):
    payment_line = models.ForeignKey(
        PurchaseBankPaymentLine,
        on_delete=models.PROTECT,
        related_name="advance_allocations",
    )
    purchase_invoice = models.ForeignKey(
        PurchaseInvoice,
        on_delete=models.PROTECT,
        related_name="advance_allocations",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=4, default=0)

    class Meta:
        ordering = ["created_at"]
