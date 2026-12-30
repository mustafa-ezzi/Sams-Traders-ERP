from decimal import Decimal

from django.db.models import Sum
from django.utils.timezone import now

from purchase.models import (
    PurchaseAdvanceAllocation,
    PurchaseBankPaymentLine,
    PurchaseInvoice,
)
from purchase.services import quantize_money


def _advance_lines_queryset(
    supplier_id,
    tenant_id=None,
    excluded_payment_ids=None,
    as_of_date=None,
):
    queryset = PurchaseBankPaymentLine.objects.filter(
        supplier_id=supplier_id,
        payment_against=PurchaseBankPaymentLine.PaymentAgainst.ADVANCE,
        deleted_at__isnull=True,
        payment__deleted_at__isnull=True,
    )
    if tenant_id:
        queryset = queryset.filter(tenant_id=tenant_id)
    if excluded_payment_ids:
        queryset = queryset.exclude(payment_id__in=excluded_payment_ids)
    if as_of_date is not None:
        queryset = queryset.filter(payment__date__lte=as_of_date)
    return queryset.order_by("payment__date", "created_at", "id")


def _allocated_for_lines(line_ids, excluded_invoice_ids=None, as_of_date=None):
    if not line_ids:
        return Decimal("0.0000")
    allocated_qs = PurchaseAdvanceAllocation.objects.filter(
        payment_line_id__in=line_ids,
        deleted_at__isnull=True,
        purchase_invoice__deleted_at__isnull=True,
    )
    if excluded_invoice_ids:
        allocated_qs = allocated_qs.exclude(purchase_invoice_id__in=excluded_invoice_ids)
    if as_of_date is not None:
        allocated_qs = allocated_qs.filter(purchase_invoice__date__lte=as_of_date)
    return quantize_money(
        allocated_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )


def get_supplier_advance_available(
    supplier_id,
    tenant_id=None,
    excluded_payment_ids=None,
    excluded_invoice_ids=None,
    as_of_date=None,
):
    lines = list(
        _advance_lines_queryset(
            supplier_id,
            tenant_id,
            excluded_payment_ids,
            as_of_date=as_of_date,
        )
    )
    if not lines:
        return Decimal("0.0000")

    paid = quantize_money(
        sum((quantize_money(line.amount) for line in lines), Decimal("0.00"))
    )
    allocated = _allocated_for_lines(
        [line.id for line in lines],
        excluded_invoice_ids=excluded_invoice_ids,
        as_of_date=as_of_date,
    )
    return max(quantize_money(paid - allocated), Decimal("0.0000"))


def get_invoice_advance_allocated(purchase_invoice, tenant_id=None, as_of_date=None):
    queryset = PurchaseAdvanceAllocation.objects.filter(
        purchase_invoice=purchase_invoice,
        deleted_at__isnull=True,
        payment_line__deleted_at__isnull=True,
        payment_line__payment__deleted_at__isnull=True,
    )
    if tenant_id:
        queryset = queryset.filter(payment_line__tenant_id=tenant_id)
    if as_of_date is not None:
        queryset = queryset.filter(payment_line__payment__date__lte=as_of_date)
    return quantize_money(
        queryset.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )


def get_payment_advance_allocated(payment):
    return quantize_money(
        PurchaseAdvanceAllocation.objects.filter(
            payment_line__payment=payment,
            deleted_at__isnull=True,
            purchase_invoice__deleted_at__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


def clear_invoice_advance_allocations(purchase_invoice):
    PurchaseAdvanceAllocation.objects.filter(
        purchase_invoice=purchase_invoice,
        deleted_at__isnull=True,
    ).update(deleted_at=now())


def clear_payment_advance_allocations(payment):
    PurchaseAdvanceAllocation.objects.filter(
        payment_line__payment=payment,
        deleted_at__isnull=True,
    ).update(deleted_at=now())


def snapshot_payment_advance_allocations(payment):
    return [
        {
            "purchase_invoice_id": allocation.purchase_invoice_id,
            "amount": allocation.amount,
        }
        for allocation in PurchaseAdvanceAllocation.objects.filter(
            payment_line__payment=payment,
            deleted_at__isnull=True,
            purchase_invoice__deleted_at__isnull=True,
        )
    ]


def _invoice_due_without_advance(purchase_invoice):
    from purchase.services import get_purchase_invoice_financials

    financials = get_purchase_invoice_financials(purchase_invoice)
    allocated = get_invoice_advance_allocated(purchase_invoice)
    due = quantize_money(
        (financials["net_amount"] or Decimal("0.00"))
        - (financials["returned_amount"] or Decimal("0.00"))
        - ((financials["paid_amount"] or Decimal("0.00")) - allocated)
    )
    return max(due, Decimal("0.0000"))


def allocate_supplier_advance_to_invoice(purchase_invoice, amount=None, tenant_id=None):
    available = get_supplier_advance_available(
        purchase_invoice.supplier_id,
        tenant_id=tenant_id,
    )
    remaining_due = quantize_money(
        _invoice_due_without_advance(purchase_invoice)
        - get_invoice_advance_allocated(purchase_invoice)
    )
    target = available if amount is None else min(quantize_money(amount), available)
    target = min(target, max(remaining_due, Decimal("0.00")))
    if target <= 0:
        return Decimal("0.0000")

    remaining = target
    for line in _advance_lines_queryset(purchase_invoice.supplier_id, tenant_id):
        line_allocated = quantize_money(
            PurchaseAdvanceAllocation.objects.filter(
                payment_line=line,
                deleted_at__isnull=True,
                purchase_invoice__deleted_at__isnull=True,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        line_available = quantize_money(quantize_money(line.amount) - line_allocated)
        if line_available <= 0:
            continue
        take = min(remaining, line_available)
        PurchaseAdvanceAllocation.objects.create(
            tenant_id=line.tenant_id,
            payment_line=line,
            purchase_invoice=purchase_invoice,
            amount=take,
        )
        remaining = quantize_money(remaining - take)
        if remaining <= 0:
            break
    return quantize_money(target - remaining)


def trim_invoice_advance_allocations(purchase_invoice):
    allocated = get_invoice_advance_allocated(purchase_invoice)
    due = _invoice_due_without_advance(purchase_invoice)
    extra = quantize_money(allocated - due)
    if extra <= 0:
        return

    remaining_extra = extra
    allocations = list(
        PurchaseAdvanceAllocation.objects.filter(
            purchase_invoice=purchase_invoice,
            deleted_at__isnull=True,
        ).order_by("-created_at", "-id")
    )
    for allocation in allocations:
        if remaining_extra <= 0:
            break
        current = quantize_money(allocation.amount)
        take = min(current, remaining_extra)
        leftover = quantize_money(current - take)
        if leftover <= 0:
            allocation.deleted_at = now()
            allocation.save(update_fields=["deleted_at", "updated_at"])
        else:
            allocation.amount = leftover
            allocation.save(update_fields=["amount", "updated_at"])
        remaining_extra = quantize_money(remaining_extra - take)


def rebind_payment_advance_allocations(payment, previous_allocations):
    if not previous_allocations:
        return
    remaining_by_invoice = {}
    for allocation in previous_allocations:
        remaining_by_invoice.setdefault(
            str(allocation["purchase_invoice_id"]), Decimal("0.00")
        )
        remaining_by_invoice[str(allocation["purchase_invoice_id"])] += quantize_money(
            allocation["amount"]
        )

    for invoice_id, amount in remaining_by_invoice.items():
        invoice = PurchaseInvoice.objects.filter(
            id=invoice_id,
            deleted_at__isnull=True,
        ).first()
        if invoice and payment.lines.filter(
            deleted_at__isnull=True,
            supplier_id=invoice.supplier_id,
            payment_against=PurchaseBankPaymentLine.PaymentAgainst.ADVANCE,
        ).exists():
            allocate_supplier_advance_to_invoice(invoice, amount=amount)


def list_unused_supplier_advances(tenant_ids, as_of_date):
    lines = (
        PurchaseBankPaymentLine.objects.filter(
            tenant_id__in=tenant_ids,
            payment_against=PurchaseBankPaymentLine.PaymentAgainst.ADVANCE,
            deleted_at__isnull=True,
            payment__deleted_at__isnull=True,
            payment__date__lte=as_of_date,
        )
        .select_related("supplier", "payment")
        .order_by("payment__date", "created_at", "id")
    )
    grouped = {}
    for line in lines:
        allocated = quantize_money(
            PurchaseAdvanceAllocation.objects.filter(
                payment_line=line,
                deleted_at__isnull=True,
                purchase_invoice__deleted_at__isnull=True,
                purchase_invoice__date__lte=as_of_date,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        unused = max(quantize_money(quantize_money(line.amount) - allocated), Decimal("0.0000"))
        if unused <= 0 or not line.supplier_id:
            continue
        key = (line.supplier_id, line.tenant_id)
        if key not in grouped:
            grouped[key] = {
                "party": line.supplier,
                "tenant_id": line.tenant_id,
                "amount": Decimal("0.0000"),
                "date": line.payment.date,
                "document_id": line.id,
            }
        grouped[key]["amount"] = quantize_money(grouped[key]["amount"] + unused)
        if line.payment.date and (
            grouped[key]["date"] is None or line.payment.date < grouped[key]["date"]
        ):
            grouped[key]["date"] = line.payment.date
    return list(grouped.values())


def apply_invoice_advance_choice(
    purchase_invoice,
    apply_advance,
    previous_supplier_id=None,
):
    if previous_supplier_id and previous_supplier_id != purchase_invoice.supplier_id:
        clear_invoice_advance_allocations(purchase_invoice)
    trim_invoice_advance_allocations(purchase_invoice)
    if apply_advance:
        allocate_supplier_advance_to_invoice(purchase_invoice)
