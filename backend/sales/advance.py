from decimal import Decimal

from django.db.models import Sum
from django.utils.timezone import now

from sales.models import SalesAdvanceAllocation, SalesBankReceiptLine, SalesInvoice
from sales.services import quantize_money


def _advance_lines_queryset(
    customer_id,
    tenant_id=None,
    excluded_receipt_ids=None,
    as_of_date=None,
):
    queryset = SalesBankReceiptLine.objects.filter(
        customer_id=customer_id,
        receipt_against=SalesBankReceiptLine.ReceiptAgainst.ADVANCE,
        deleted_at__isnull=True,
        receipt__deleted_at__isnull=True,
    )
    if tenant_id:
        queryset = queryset.filter(tenant_id=tenant_id)
    if excluded_receipt_ids:
        queryset = queryset.exclude(receipt_id__in=excluded_receipt_ids)
    if as_of_date is not None:
        queryset = queryset.filter(receipt__date__lte=as_of_date)
    return queryset.order_by("receipt__date", "created_at", "id")


def _allocated_for_lines(line_ids, excluded_invoice_ids=None, as_of_date=None):
    if not line_ids:
        return Decimal("0.0000")
    allocated_qs = SalesAdvanceAllocation.objects.filter(
        receipt_line_id__in=line_ids,
        deleted_at__isnull=True,
        sales_invoice__deleted_at__isnull=True,
    )
    if excluded_invoice_ids:
        allocated_qs = allocated_qs.exclude(sales_invoice_id__in=excluded_invoice_ids)
    if as_of_date is not None:
        allocated_qs = allocated_qs.filter(sales_invoice__date__lte=as_of_date)
    return quantize_money(
        allocated_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )


def get_customer_advance_available(
    customer_id,
    tenant_id=None,
    excluded_receipt_ids=None,
    excluded_invoice_ids=None,
    as_of_date=None,
):
    lines = list(
        _advance_lines_queryset(
            customer_id,
            tenant_id,
            excluded_receipt_ids,
            as_of_date=as_of_date,
        )
    )
    if not lines:
        return Decimal("0.0000")

    received = quantize_money(
        sum((quantize_money(line.amount) for line in lines), Decimal("0.00"))
    )
    allocated = _allocated_for_lines(
        [line.id for line in lines],
        excluded_invoice_ids=excluded_invoice_ids,
        as_of_date=as_of_date,
    )
    return max(quantize_money(received - allocated), Decimal("0.0000"))


def get_invoice_advance_allocated(sales_invoice, tenant_id=None, as_of_date=None):
    queryset = SalesAdvanceAllocation.objects.filter(
        sales_invoice=sales_invoice,
        deleted_at__isnull=True,
        receipt_line__deleted_at__isnull=True,
        receipt_line__receipt__deleted_at__isnull=True,
    )
    if tenant_id:
        queryset = queryset.filter(receipt_line__tenant_id=tenant_id)
    if as_of_date is not None:
        queryset = queryset.filter(receipt_line__receipt__date__lte=as_of_date)
    return quantize_money(
        queryset.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    )


def get_receipt_advance_allocated(receipt):
    return quantize_money(
        SalesAdvanceAllocation.objects.filter(
            receipt_line__receipt=receipt,
            deleted_at__isnull=True,
            sales_invoice__deleted_at__isnull=True,
        ).aggregate(total=Sum("amount"))["total"]
        or Decimal("0.00")
    )


def clear_invoice_advance_allocations(sales_invoice):
    SalesAdvanceAllocation.objects.filter(
        sales_invoice=sales_invoice,
        deleted_at__isnull=True,
    ).update(deleted_at=now())


def clear_receipt_advance_allocations(receipt):
    SalesAdvanceAllocation.objects.filter(
        receipt_line__receipt=receipt,
        deleted_at__isnull=True,
    ).update(deleted_at=now())


def snapshot_receipt_advance_allocations(receipt):
    return [
        {
            "sales_invoice_id": allocation.sales_invoice_id,
            "amount": allocation.amount,
        }
        for allocation in SalesAdvanceAllocation.objects.filter(
            receipt_line__receipt=receipt,
            deleted_at__isnull=True,
            sales_invoice__deleted_at__isnull=True,
        )
    ]


def _invoice_due_without_advance(sales_invoice, tenant_id=None):
    from sales.services import get_sales_invoice_financials

    financials = get_sales_invoice_financials(
        sales_invoice,
        tenant_id=tenant_id,
        include_unallocated=False,
    )
    allocated = get_invoice_advance_allocated(sales_invoice, tenant_id=tenant_id)
    due = quantize_money(
        (financials["net_amount"] or Decimal("0.00"))
        - (financials["returned_amount"] or Decimal("0.00"))
        - ((financials["received_amount"] or Decimal("0.00")) - allocated)
    )
    return max(due, Decimal("0.0000"))


def allocate_customer_advance_to_invoice(sales_invoice, amount=None, tenant_id=None):
    available = get_customer_advance_available(
        sales_invoice.customer_id,
        tenant_id=tenant_id,
    )
    remaining_due = quantize_money(
        _invoice_due_without_advance(sales_invoice, tenant_id=tenant_id)
        - get_invoice_advance_allocated(sales_invoice, tenant_id=tenant_id)
    )
    target = available if amount is None else min(quantize_money(amount), available)
    target = min(target, max(remaining_due, Decimal("0.00")))
    if target <= 0:
        return Decimal("0.0000")

    remaining = target
    for line in _advance_lines_queryset(sales_invoice.customer_id, tenant_id):
        line_allocated = quantize_money(
            SalesAdvanceAllocation.objects.filter(
                receipt_line=line,
                deleted_at__isnull=True,
                sales_invoice__deleted_at__isnull=True,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        line_available = quantize_money(quantize_money(line.amount) - line_allocated)
        if line_available <= 0:
            continue
        take = min(remaining, line_available)
        SalesAdvanceAllocation.objects.create(
            tenant_id=line.tenant_id,
            receipt_line=line,
            sales_invoice=sales_invoice,
            amount=take,
        )
        remaining = quantize_money(remaining - take)
        if remaining <= 0:
            break
    return quantize_money(target - remaining)


def trim_invoice_advance_allocations(sales_invoice):
    allocated = get_invoice_advance_allocated(sales_invoice)
    due = _invoice_due_without_advance(sales_invoice)
    extra = quantize_money(allocated - due)
    if extra <= 0:
        return

    remaining_extra = extra
    allocations = list(
        SalesAdvanceAllocation.objects.filter(
            sales_invoice=sales_invoice,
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


def rebind_receipt_advance_allocations(receipt, previous_allocations):
    if not previous_allocations:
        return
    remaining_by_invoice = {}
    for allocation in previous_allocations:
        remaining_by_invoice.setdefault(str(allocation["sales_invoice_id"]), Decimal("0.00"))
        remaining_by_invoice[str(allocation["sales_invoice_id"])] += quantize_money(
            allocation["amount"]
        )

    for invoice_id, amount in remaining_by_invoice.items():
        invoice = SalesInvoice.objects.filter(
            id=invoice_id,
            deleted_at__isnull=True,
        ).first()
        if invoice and receipt.lines.filter(
            deleted_at__isnull=True,
            customer_id=invoice.customer_id,
            receipt_against=SalesBankReceiptLine.ReceiptAgainst.ADVANCE,
        ).exists():
            allocate_customer_advance_to_invoice(invoice, amount=amount)


def list_unused_customer_advances(tenant_ids, as_of_date):
    lines = (
        SalesBankReceiptLine.objects.filter(
            tenant_id__in=tenant_ids,
            receipt_against=SalesBankReceiptLine.ReceiptAgainst.ADVANCE,
            deleted_at__isnull=True,
            receipt__deleted_at__isnull=True,
            receipt__date__lte=as_of_date,
        )
        .select_related("customer", "receipt")
        .order_by("receipt__date", "created_at", "id")
    )
    unused_rows = []
    grouped = {}
    for line in lines:
        allocated = quantize_money(
            SalesAdvanceAllocation.objects.filter(
                receipt_line=line,
                deleted_at__isnull=True,
                sales_invoice__deleted_at__isnull=True,
                sales_invoice__date__lte=as_of_date,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        unused = max(quantize_money(quantize_money(line.amount) - allocated), Decimal("0.0000"))
        if unused <= 0 or not line.customer_id:
            continue
        key = (line.customer_id, line.tenant_id)
        if key not in grouped:
            grouped[key] = {
                "party": line.customer,
                "tenant_id": line.tenant_id,
                "amount": Decimal("0.0000"),
                "date": line.receipt.date,
                "document_id": line.id,
            }
        grouped[key]["amount"] = quantize_money(grouped[key]["amount"] + unused)
        if line.receipt.date and (
            grouped[key]["date"] is None or line.receipt.date < grouped[key]["date"]
        ):
            grouped[key]["date"] = line.receipt.date
    unused_rows.extend(grouped.values())
    return unused_rows


def apply_invoice_advance_choice(sales_invoice, apply_advance, previous_customer_id=None):
    if previous_customer_id and previous_customer_id != sales_invoice.customer_id:
        clear_invoice_advance_allocations(sales_invoice)
    trim_invoice_advance_allocations(sales_invoice)
    if apply_advance:
        allocate_customer_advance_to_invoice(sales_invoice)
