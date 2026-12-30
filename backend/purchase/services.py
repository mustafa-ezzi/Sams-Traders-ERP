from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from inventory.models import PartyOpeningBalance, ProductStock
from purchase.models import PurchaseBankPaymentLine, PurchaseReturnLine


FOUR_PLACES = Decimal("0.0001")


def quantize_money(value):
    return Decimal(value).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)


def get_purchase_return_line_metrics(
    invoice_line,
    excluded_return_line_ids=None,
    excluded_purchase_return_id=None,
):
    """
    Remaining returnable qty for a purchase invoice line.

    On edit, exclude the return being edited so its quantity is available again.
    """
    excluded_return_line_ids = excluded_return_line_ids or []

    queryset = PurchaseReturnLine.objects.filter(
        purchase_invoice_line=invoice_line,
        deleted_at__isnull=True,
        purchase_return__deleted_at__isnull=True,
    )
    if excluded_purchase_return_id:
        queryset = queryset.exclude(purchase_return_id=excluded_purchase_return_id)
    if excluded_return_line_ids:
        queryset = queryset.exclude(id__in=excluded_return_line_ids)

    returned_total = (
        queryset.aggregate(total=Sum("quantity"))["total"] or Decimal("0.00")
    )

    current_stock = (
        ProductStock.objects.filter(
            tenant_id=invoice_line.tenant_id,
            warehouse_id=invoice_line.invoice.warehouse_id,
            product_id=invoice_line.product_id,
            deleted_at__isnull=True,
        )
        .values_list("quantity", flat=True)
        .first()
        or Decimal("0.00")
    )

    remaining_invoice_quantity = max(
        quantize_money(invoice_line.quantity - returned_total),
        Decimal("0.00"),
    )
    available_return_quantity = min(remaining_invoice_quantity, quantize_money(current_stock))
    sold_quantity = max(
        quantize_money(remaining_invoice_quantity - available_return_quantity),
        Decimal("0.00"),
    )

    return {
        "returned_total": quantize_money(returned_total),
        "remaining_invoice_quantity": remaining_invoice_quantity,
        "available_return_quantity": quantize_money(available_return_quantity),
        "sold_quantity": sold_quantity,
    }


def get_purchase_invoice_financials(
    purchase_invoice,
    excluded_payment_ids=None,
    as_of_date=None,
):
    from purchase.models import PurchaseReturn

    excluded_payment_ids = excluded_payment_ids or []

    returns_qs = PurchaseReturn.objects.filter(
        purchase_invoice=purchase_invoice,
        deleted_at__isnull=True,
    )
    if as_of_date is not None:
        returns_qs = returns_qs.filter(date__lte=as_of_date)

    line_returned = (
        PurchaseReturnLine.objects.filter(
            purchase_return__in=returns_qs,
            deleted_at__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    if line_returned:
        returned_amount = line_returned
    else:
        returned_amount = (
            returns_qs.aggregate(total=Sum("gross_amount"))["total"]
            or Decimal("0.00")
        )

    payments_qs = PurchaseBankPaymentLine.objects.filter(
        purchase_invoice=purchase_invoice,
        payment_against=PurchaseBankPaymentLine.PaymentAgainst.INVOICE,
        deleted_at__isnull=True,
        payment__deleted_at__isnull=True,
    ).exclude(payment_id__in=excluded_payment_ids)
    if as_of_date is not None:
        payments_qs = payments_qs.filter(payment__date__lte=as_of_date)

    paid_amount = (
        payments_qs.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    from purchase.advance import get_invoice_advance_allocated

    paid_amount += get_invoice_advance_allocated(
        purchase_invoice,
        as_of_date=as_of_date,
    )

    net_amount = quantize_money(purchase_invoice.net_amount or Decimal("0.00"))
    returned_amount = quantize_money(returned_amount)
    paid_amount = quantize_money(paid_amount)
    raw_balance = quantize_money(net_amount - returned_amount - paid_amount)
    balance_amount = max(raw_balance, Decimal("0.00"))

    return {
        "net_amount": net_amount,
        "returned_amount": returned_amount,
        "paid_amount": paid_amount,
        "balance_amount": balance_amount,
        "raw_balance": raw_balance,
    }


def get_supplier_opening_balance_financials(
    opening_balance,
    excluded_payment_ids=None,
    as_of_date=None,
):
    excluded_payment_ids = excluded_payment_ids or []

    opening_amount = quantize_money(opening_balance.amount or Decimal("0.00"))
    payments_qs = PurchaseBankPaymentLine.objects.filter(
        party_opening_balance=opening_balance,
        payment_against=PurchaseBankPaymentLine.PaymentAgainst.OPENING_BALANCE,
        deleted_at__isnull=True,
        payment__deleted_at__isnull=True,
    ).exclude(payment_id__in=excluded_payment_ids)
    if as_of_date is not None:
        payments_qs = payments_qs.filter(payment__date__lte=as_of_date)

    paid_amount = (
        payments_qs.aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )
    paid_amount = quantize_money(paid_amount)
    raw_balance = quantize_money(opening_amount - paid_amount)
    balance_amount = raw_balance

    return {
        "opening_amount": opening_amount,
        "paid_amount": paid_amount,
        "balance_amount": balance_amount,
        "raw_balance": raw_balance,
    }
