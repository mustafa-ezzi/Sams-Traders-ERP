from decimal import Decimal

from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Min, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import now
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from accounts.journal import (
    delete_journal_entry,
    sync_purchase_bank_payment_journal,
    sync_purchase_invoice_journal,
    sync_purchase_return_journal,
)
from accounts.access_control import (
    PurchaseBankPaymentAccessPermission,
    PurchaseInvoiceAccessPermission,
    PurchaseReturnAccessPermission,
)
from accounts.audit_mixin import AuditedModelMixin
from accounts.models import JournalEntry
from inventory.models import PartyOpeningBalance, Product, ProductStock, RawMaterial, Stock
from inventory.pagination import StandardResultsSetPagination
from inventory.services import (
    get_current_product_average_cost,
    rebuild_product_costing,
    sync_product_stock_quantity,
    sync_raw_material_stock_quantity,
)
from purchase.models import (
    PurchaseAdvanceAllocation,
    PurchaseBankPayment,
    PurchaseBankPaymentLine,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseReturn,
    PurchaseReturnLine,
)
from purchase.serializers import (
    PurchaseBankPaymentSerializer,
    PurchaseInvoiceSerializer,
    PurchaseReturnInvoiceLinePreviewSerializer,
    PurchaseReturnSerializer,
)
from purchase.services import (
    get_purchase_invoice_financials,
    get_purchase_return_line_metrics,
    get_supplier_opening_balance_financials,
    quantize_money,
)
from accounts.models import Dimension
from common.tenancy import get_request_tenant_filter, get_shared_tenant_ids


class PurchaseInvoiceViewSet(AuditedModelMixin, viewsets.ModelViewSet):
    audit_entity_type = "purchase_invoice"
    serializer_class = PurchaseInvoiceSerializer
    permission_classes = [PurchaseInvoiceAccessPermission]
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    ordering_fields = [
        "invoice_number",
        "date",
        "due_date",
        "supplier__business_name",
        "warehouse__name",
        "gross_amount",
        "_paid_amount",
        "_balance_amount",
        "created_at",
        "id",
    ]
    ordering = ["-created_at", "-date", "-id"]
    search_fields = ["invoice_number", "supplier__business_name", "remarks", "warehouse__name"]

    def get_queryset(self):
        returned_amount_subquery = (
            PurchaseReturn.objects.filter(
                tenant_id=OuterRef("tenant_id"),
                purchase_invoice_id=OuterRef("pk"),
                deleted_at__isnull=True,
            )
            .values("purchase_invoice_id")
            .annotate(total=Sum("gross_amount"))
            .values("total")[:1]
        )
        paid_amount_subquery = (
            PurchaseBankPaymentLine.objects.filter(
                payment__tenant_id=OuterRef("tenant_id"),
                purchase_invoice_id=OuterRef("pk"),
                deleted_at__isnull=True,
                payment__deleted_at__isnull=True,
            )
            .values("purchase_invoice_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        advance_amount_subquery = (
            PurchaseAdvanceAllocation.objects.filter(
                purchase_invoice_id=OuterRef("pk"),
                deleted_at__isnull=True,
                payment_line__deleted_at__isnull=True,
                payment_line__payment__deleted_at__isnull=True,
            )
            .values("purchase_invoice_id")
            .annotate(total=Sum("amount"))
            .values("total")[:1]
        )
        return (
            PurchaseInvoice.objects.filter(
                **get_request_tenant_filter(self.request),
                deleted_at__isnull=True,
            )
            .select_related("supplier", "warehouse")
            .prefetch_related(
                Prefetch(
                    "lines",
                    queryset=PurchaseInvoiceLine.objects.filter(
                        deleted_at__isnull=True,
                    ).select_related("product", "product__unit", "raw_material", "raw_material__purchase_unit", "uom"),
                )
            )
            .annotate(
                _returned_amount=Coalesce(
                    Subquery(returned_amount_subquery),
                    Value(0),
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                ),
                _paid_amount=Coalesce(
                    Subquery(paid_amount_subquery),
                    Value(0),
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                )
                + Coalesce(
                    Subquery(advance_amount_subquery),
                    Value(0),
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                ),
            )
            .annotate(
                _balance_amount=ExpressionWrapper(
                    F("net_amount") - F("_returned_amount") - F("_paid_amount"),
                    output_field=DecimalField(max_digits=14, decimal_places=4),
                )
            )
        )

    def _get_serializable_invoice(self, invoice_id):
        return self.get_queryset().get(id=invoice_id)

    def _sync_invoice_inventory_stock(self, invoice):
        product_line_pairs = list(
            invoice.lines.filter(
                deleted_at__isnull=True,
                item_type="FINISHED_GOOD",
                product_id__isnull=False,
            ).values_list("tenant_id", "product_id").distinct()
        )
        product_ids_by_tenant = {}
        for line_tenant_id, product_id in product_line_pairs:
            product_ids_by_tenant.setdefault(line_tenant_id, set()).add(product_id)
            sync_product_stock_quantity(line_tenant_id, invoice.warehouse_id, product_id)
        for line_tenant_id, product_ids in product_ids_by_tenant.items():
            rebuild_product_costing(line_tenant_id, product_ids)
        raw_material_ids = list(
            invoice.lines.filter(
                deleted_at__isnull=True,
                item_type="RAW_MATERIAL",
                raw_material_id__isnull=False,
            ).values_list("raw_material_id", flat=True).distinct()
        )
        for raw_material_id in raw_material_ids:
            sync_raw_material_stock_quantity(
                invoice.tenant_id,
                invoice.warehouse_id,
                raw_material_id,
            )

    def _sync_product_stock_pairs(self, tenant_id, warehouse_id, product_ids):
        product_ids_by_tenant = {}
        for item in product_ids:
            if isinstance(item, (list, tuple)):
                line_tenant_id, product_id = item
            else:
                line_tenant_id, product_id = tenant_id, item
            if product_id:
                product_ids_by_tenant.setdefault(line_tenant_id, set()).add(product_id)
        for line_tenant_id, scoped_product_ids in product_ids_by_tenant.items():
            for product_id in scoped_product_ids:
                sync_product_stock_quantity(line_tenant_id, warehouse_id, product_id)
            rebuild_product_costing(line_tenant_id, scoped_product_ids)

    def _sync_raw_material_stock_pairs(self, tenant_id, warehouse_id, raw_material_ids):
        for raw_material_id in {raw_material_id for raw_material_id in raw_material_ids if raw_material_id}:
            sync_raw_material_stock_quantity(tenant_id, warehouse_id, raw_material_id)

    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            invoice = serializer.save()
            self._sync_invoice_inventory_stock(invoice)
            sync_purchase_invoice_journal(self._get_serializable_invoice(invoice.id))
        response_serializer = self.get_serializer(
            self._get_serializable_invoice(invoice.id)
        )
        return Response(
            {
                "data": response_serializer.data,
                "message": "Purchase invoice created successfully",
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        old_warehouse_id = instance.warehouse_id
        old_product_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("tenant_id", "product_id")
        )
        old_raw_material_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("raw_material_id", flat=True)
        )
        with transaction.atomic():
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            invoice = serializer.save()
            self._sync_invoice_inventory_stock(invoice)
            self._sync_product_stock_pairs(instance.tenant_id, old_warehouse_id, old_product_ids)
            self._sync_raw_material_stock_pairs(instance.tenant_id, old_warehouse_id, old_raw_material_ids)
            sync_purchase_invoice_journal(self._get_serializable_invoice(invoice.id))
        response_serializer = self.get_serializer(
            self._get_serializable_invoice(invoice.id)
        )
        return Response(response_serializer.data)

    def perform_destroy(self, instance):
        instance.deleted_at = now()
        instance.save(update_fields=["deleted_at", "updated_at"])
        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        tenant_id = instance.tenant_id
        warehouse_id = instance.warehouse_id
        product_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("tenant_id", "product_id")
        )
        raw_material_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("raw_material_id", flat=True)
        )
        with transaction.atomic():
            from purchase.advance import clear_invoice_advance_allocations

            clear_invoice_advance_allocations(instance)
            self.perform_destroy(instance)
            self._sync_product_stock_pairs(tenant_id, warehouse_id, product_ids)
            self._sync_raw_material_stock_pairs(tenant_id, warehouse_id, raw_material_ids)
            delete_journal_entry(
                JournalEntry.SourceType.PURCHASE_INVOICE,
                instance.id,
                tenant_id,
            )
        return Response(
            {"data": None, "message": "Purchase invoice deleted successfully"},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="advance-balance")
    def advance_balance(self, request):
        from purchase.advance import (
            get_invoice_advance_allocated,
            get_supplier_advance_available,
        )

        supplier_id = request.query_params.get("supplier_id")
        invoice_id = request.query_params.get("invoice_id")
        if not supplier_id:
            return Response(
                {
                    "data": {
                        "available_amount": "0.0000",
                        "allocated_amount": "0.0000",
                    }
                }
            )

        available = get_supplier_advance_available(supplier_id)
        allocated = Decimal("0.0000")
        if invoice_id:
            invoice = PurchaseInvoice.objects.filter(
                id=invoice_id,
                deleted_at__isnull=True,
            ).first()
            if invoice:
                allocated = get_invoice_advance_allocated(invoice)
        return Response(
            {
                "data": {
                    "available_amount": str(available),
                    "allocated_amount": str(allocated),
                }
            }
        )

    @action(detail=False, methods=["get"], url_path="product-options")
    def product_options(self, request):
        tenant_ids = get_shared_tenant_ids(request)
        warehouse_id = request.query_params.get("warehouse_id")
        search = request.query_params.get("search", "").strip()
        dimension_names = {
            row["code"]: row["name"]
            for row in Dimension.objects.filter(code__in=tenant_ids).values("code", "name")
        }

        product_queryset = Product.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            product_type__in=["FINISHED_GOOD", "READY_MADE"],
        ).select_related("unit", "brand", "category").order_by("tenant_id", "name")

        if search:
            product_queryset = product_queryset.filter(name__icontains=search)

        items = []
        for product in product_queryset:
            quantity = Decimal("0.00")
            if warehouse_id:
                stock = ProductStock.objects.filter(
                    tenant_id=product.tenant_id,
                    warehouse_id=warehouse_id,
                    product_id=product.id,
                    deleted_at__isnull=True,
                ).first()
                quantity = stock.quantity if stock else Decimal("0.00")
            items.append(
                {
                    "id": str(product.id),
                    "item_type": "FINISHED_GOOD",
                    "name": product.name,
                    "brand_name": product.brand.name if product.brand else "",
                    "category_name": product.category.name if product.category else "",
                    "dimension_code": product.tenant_id,
                    "dimension_name": dimension_names.get(product.tenant_id, product.tenant_id),
                    "quantity": str(quantity),
                    "unit": product.unit.name if product.unit else None,
                    "product_type": product.product_type,
                    "net_amount": str(product.net_amount),
                    "average_cost": str(get_current_product_average_cost(product.tenant_id, product.id)),
                }
            )

        raw_queryset = RawMaterial.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).select_related("purchase_unit", "brand", "category").order_by("tenant_id", "name")
        if search:
            raw_queryset = raw_queryset.filter(
                Q(name__icontains=search)
                | Q(brand__name__icontains=search)
                | Q(category__name__icontains=search)
            )

        for raw_material in raw_queryset:
            quantity = Decimal("0.00")
            if warehouse_id:
                stock = Stock.objects.filter(
                    tenant_id=raw_material.tenant_id,
                    warehouse_id=warehouse_id,
                    raw_material_id=raw_material.id,
                    deleted_at__isnull=True,
                ).first()
                quantity = stock.quantity if stock else Decimal("0.00")
            items.append(
                {
                    "id": str(raw_material.id),
                    "item_type": "RAW_MATERIAL",
                    "name": raw_material.name,
                    "brand_name": raw_material.brand.name if raw_material.brand else "",
                    "category_name": raw_material.category.name if raw_material.category else "",
                    "dimension_code": raw_material.tenant_id,
                    "dimension_name": dimension_names.get(
                        raw_material.tenant_id, raw_material.tenant_id
                    ),
                    "quantity": str(quantity),
                    "unit": raw_material.purchase_unit.name,
                    "product_type": "RAW_MATERIAL",
                    "net_amount": str(raw_material.purchase_price),
                }
            )

        return Response({"data": items})


class PurchaseReturnViewSet(AuditedModelMixin, viewsets.ModelViewSet):
    audit_entity_type = "purchase_return"
    serializer_class = PurchaseReturnSerializer
    permission_classes = [PurchaseReturnAccessPermission]
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    ordering_fields = [
        "return_number",
        "date",
        "supplier__business_name",
        "purchase_invoice__invoice_number",
        "gross_amount",
            "created_at",
        "id",
    ]
    ordering = ["-created_at", "-date", "-id"]
    search_fields = [
        "return_number",
        "purchase_invoice__invoice_number",
        "supplier__business_name",
        "remarks",
    ]

    def get_queryset(self):
        return (
            PurchaseReturn.objects.filter(
                **get_request_tenant_filter(self.request),
                deleted_at__isnull=True,
            )
            .select_related("supplier", "purchase_invoice", "purchase_invoice__warehouse")
            .prefetch_related(
                Prefetch(
                    "lines",
                    queryset=PurchaseReturnLine.objects.filter(
                        deleted_at__isnull=True,
                    ).select_related("product", "purchase_invoice_line"),
                )
            )
            .order_by("-date", "-created_at")
        )

    def _get_serializable_return(self, purchase_return_id):
        return self.get_queryset().get(id=purchase_return_id)

    def _sync_purchase_return_stock(self, purchase_return):
        product_ids = list(
            purchase_return.lines.filter(deleted_at__isnull=True)
            .values_list("tenant_id", "product_id")
            .distinct()
        )
        self._sync_product_stock_pairs(
            purchase_return.tenant_id,
            purchase_return.purchase_invoice.warehouse_id,
            product_ids,
        )

    def _sync_product_stock_pairs(self, tenant_id, warehouse_id, product_ids):
        product_ids_by_tenant = {}
        for item in product_ids:
            if isinstance(item, (list, tuple)):
                line_tenant_id, product_id = item
            else:
                line_tenant_id, product_id = tenant_id, item
            if product_id:
                product_ids_by_tenant.setdefault(line_tenant_id, set()).add(product_id)
        for line_tenant_id, scoped_product_ids in product_ids_by_tenant.items():
            for product_id in scoped_product_ids:
                sync_product_stock_quantity(line_tenant_id, warehouse_id, product_id)
            rebuild_product_costing(line_tenant_id, scoped_product_ids)

    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            purchase_return = serializer.save()
            self._sync_purchase_return_stock(purchase_return)
            sync_purchase_return_journal(self._get_serializable_return(purchase_return.id))
        response_serializer = self.get_serializer(
            self._get_serializable_return(purchase_return.id)
        )
        return Response(
            {
                "data": response_serializer.data,
                "message": "Purchase return created successfully",
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        old_warehouse_id = instance.purchase_invoice.warehouse_id
        old_product_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("tenant_id", "product_id")
        )
        with transaction.atomic():
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            purchase_return = serializer.save()
            self._sync_purchase_return_stock(purchase_return)
            self._sync_product_stock_pairs(instance.tenant_id, old_warehouse_id, old_product_ids)
            sync_purchase_return_journal(self._get_serializable_return(purchase_return.id))
        response_serializer = self.get_serializer(
            self._get_serializable_return(purchase_return.id)
        )
        return Response(response_serializer.data)

    def perform_destroy(self, instance):
        instance.deleted_at = now()
        instance.save(update_fields=["deleted_at", "updated_at"])
        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        tenant_id = instance.tenant_id
        warehouse_id = instance.purchase_invoice.warehouse_id
        product_ids = list(
            instance.lines.filter(deleted_at__isnull=True).values_list("tenant_id", "product_id")
        )
        with transaction.atomic():
            self.perform_destroy(instance)
            self._sync_product_stock_pairs(tenant_id, warehouse_id, product_ids)
            delete_journal_entry(
                JournalEntry.SourceType.PURCHASE_RETURN,
                instance.id,
                tenant_id,
            )
        return Response(
            {"data": None, "message": "Purchase return deleted successfully"},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="invoice-options")
    def invoice_options(self, request):
        tenant_id = request.user.tenant_id
        supplier_id = request.query_params.get("supplier_id")

        if not supplier_id:
            return Response({"data": []})

        invoices = (
            PurchaseInvoice.objects.filter(
                tenant_id=tenant_id,
                supplier_id=supplier_id,
                deleted_at__isnull=True,
            )
            .order_by("-date", "-created_at")
            .values("id", "invoice_number", "date")
        )
        return Response({"data": list(invoices)})

    @action(detail=False, methods=["get"], url_path="invoice-lines")
    def invoice_lines(self, request):
        tenant_id = request.user.tenant_id
        purchase_invoice_id = request.query_params.get("purchase_invoice_id")
        purchase_return_id = request.query_params.get("purchase_return_id")

        if not purchase_invoice_id:
            raise ValidationError({"purchase_invoice_id": "Purchase invoice is required."})

        tenant_ids = get_shared_tenant_ids(request)
        try:
            invoice = (
                PurchaseInvoice.objects.select_related("warehouse", "supplier")
                .filter(id=purchase_invoice_id, deleted_at__isnull=True)
                .filter(Q(tenant_id__in=tenant_ids) | Q(lines__tenant_id__in=tenant_ids))
                .distinct()
                .get()
            )
        except PurchaseInvoice.DoesNotExist:
            raise ValidationError({"purchase_invoice_id": "Purchase invoice not found for this tenant."})

        excluded_return_line_ids = []
        existing_quantities = {}
        if purchase_return_id:
            try:
                current_return = PurchaseReturn.objects.get(
                    id=purchase_return_id,
                    tenant_id=tenant_id,
                    deleted_at__isnull=True,
                )
            except PurchaseReturn.DoesNotExist:
                raise ValidationError({"purchase_return_id": "Purchase return not found for this tenant."})

            excluded_return_line_ids = list(
                current_return.lines.filter(deleted_at__isnull=True).values_list("id", flat=True)
            )
            existing_quantities = {
                str(line.purchase_invoice_line_id): quantize_money(line.quantity)
                for line in current_return.lines.filter(deleted_at__isnull=True).select_related(
                    "purchase_invoice_line"
                )
            }

        payload = []
        invoice_lines = invoice.lines.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            item_type="FINISHED_GOOD",
        ).select_related("product")
        for invoice_line in invoice_lines:
            metrics = get_purchase_return_line_metrics(
                invoice_line,
                excluded_return_line_ids=excluded_return_line_ids,
            )
            current_return_qty = existing_quantities.get(str(invoice_line.id), Decimal("0.00"))
            # available_return_quantity already excludes this return's lines
            max_return_quantity = metrics["available_return_quantity"]
            payload.append(
                {
                    "purchase_invoice_line_id": invoice_line.id,
                    "product_id": invoice_line.product_id,
                    "product_name": invoice_line.product.name,
                    "purchased_quantity": quantize_money(invoice_line.quantity),
                    "sold_quantity": metrics["sold_quantity"],
                    "return_quantity": current_return_qty,
                    "unit": "Each",
                    "rate": quantize_money(invoice_line.rate),
                    "amount": quantize_money(invoice_line.rate * current_return_qty),
                    "max_return_quantity": max_return_quantity,
                }
            )

        return Response(
            {
                "data": {
                    "purchase_invoice_id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "warehouse_id": str(invoice.warehouse_id),
                    "warehouse_name": invoice.warehouse.name,
                    "supplier_id": str(invoice.supplier_id),
                    "supplier_name": invoice.supplier.business_name,
                    "lines": PurchaseReturnInvoiceLinePreviewSerializer(payload, many=True).data,
                }
            }
        )


class PurchaseBankPaymentViewSet(AuditedModelMixin, viewsets.ModelViewSet):
    audit_entity_type = "purchase_bank_payment"
    serializer_class = PurchaseBankPaymentSerializer
    permission_classes = [PurchaseBankPaymentAccessPermission]
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    ordering_fields = [
        "payment_number",
        "date",
        "bank_account__name",
        "bank_account__code",
        "amount",
        "_line_count",
        "_supplier_name",
        "_reference_name",
            "created_at",
        "id",
    ]
    ordering = ["-created_at", "-date", "-id"]
    search_fields = [
        "payment_number",
        "lines__purchase_invoice__invoice_number",
        "lines__supplier__business_name",
        "bank_account__name",
        "remarks",
    ]

    def get_queryset(self):
        active_lines = Q(lines__deleted_at__isnull=True)
        return (
            PurchaseBankPayment.objects.filter(
                **get_request_tenant_filter(self.request),
                deleted_at__isnull=True,
            )
            .select_related("bank_account")
            .prefetch_related(
                "lines__supplier",
                "lines__purchase_invoice",
            )
            .annotate(
                _line_count=Count("lines", filter=active_lines, distinct=True),
                _supplier_name=Min(
                    "lines__supplier__business_name",
                    filter=active_lines,
                ),
                _reference_name=Min(
                    "lines__purchase_invoice__invoice_number",
                    filter=active_lines,
                ),
            )
            .distinct()
        )

    def _get_serializable_payment(self, payment_id):
        return self.get_queryset().get(id=payment_id)

    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            payment = serializer.save()
            sync_purchase_bank_payment_journal(self._get_serializable_payment(payment.id))
        response_serializer = self.get_serializer(
            self._get_serializable_payment(payment.id)
        )
        return Response(
            {
                "data": response_serializer.data,
                "message": "Purchase bank payment created successfully",
            },
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        with transaction.atomic():
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            serializer.is_valid(raise_exception=True)
            payment = serializer.save()
            sync_purchase_bank_payment_journal(self._get_serializable_payment(payment.id))
        response_serializer = self.get_serializer(
            self._get_serializable_payment(payment.id)
        )
        return Response(response_serializer.data)

    def perform_destroy(self, instance):
        instance.deleted_at = now()
        instance.save(update_fields=["deleted_at", "updated_at"])

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        with transaction.atomic():
            from purchase.advance import clear_payment_advance_allocations

            clear_payment_advance_allocations(instance)
            self.perform_destroy(instance)
            delete_journal_entry(
                JournalEntry.SourceType.PURCHASE_BANK_PAYMENT,
                instance.id,
                instance.tenant_id,
            )
        return Response(
            {"data": None, "message": "Purchase bank payment deleted successfully"},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="invoice-options")
    def invoice_options(self, request):
        tenant_ids = get_shared_tenant_ids(request)
        supplier_id = request.query_params.get("supplier_id")
        payment_id = request.query_params.get("payment_id")

        if not supplier_id:
            return Response({"data": []})

        current_payment = None
        current_invoice_ids = set()
        current_opening_ids = set()
        if payment_id:
            try:
                current_payment = PurchaseBankPayment.objects.prefetch_related("lines").get(
                    id=payment_id,
                    tenant_id__in=tenant_ids,
                    deleted_at__isnull=True,
                )
            except PurchaseBankPayment.DoesNotExist:
                raise ValidationError({"payment_id": "Purchase bank payment not found."})
            for line in current_payment.lines.filter(deleted_at__isnull=True):
                if line.purchase_invoice_id:
                    current_invoice_ids.add(line.purchase_invoice_id)
                if line.party_opening_balance_id:
                    current_opening_ids.add(line.party_opening_balance_id)

        invoices = (
            PurchaseInvoice.objects.filter(
                tenant_id__in=tenant_ids,
                supplier_id=supplier_id,
                deleted_at__isnull=True,
            )
            .order_by("date", "created_at")
        )

        payload = []
        for invoice in invoices:
            excluded_payment_ids = [current_payment.id] if current_payment else []
            financials = get_purchase_invoice_financials(
                invoice,
                excluded_payment_ids=excluded_payment_ids,
            )
            include_current_invoice = invoice.id in current_invoice_ids
            if financials["balance_amount"] <= Decimal("0.00") and not include_current_invoice:
                continue

            payload.append(
                {
                    "payment_against": PurchaseBankPaymentLine.PaymentAgainst.INVOICE,
                    "id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "date": invoice.date,
                    "tenant_id": invoice.tenant_id,
                    "net_amount": str(financials["net_amount"]),
                    "returned_amount": str(financials["returned_amount"]),
                    "paid_amount": str(financials["paid_amount"]),
                    "balance_amount": str(financials["balance_amount"]),
                }
            )

        opening_qs = PartyOpeningBalance.objects.select_related("supplier").filter(
            tenant_id__in=tenant_ids,
            supplier_id=supplier_id,
            party_type=PartyOpeningBalance.PartyType.SUPPLIER,
            deleted_at__isnull=True,
        ).order_by("date", "created_at")
        for opening in opening_qs:
            include_current_opening = opening.id in current_opening_ids
            excluded_ids = [current_payment.id] if current_payment else []
            opening_financials = get_supplier_opening_balance_financials(
                opening,
                excluded_payment_ids=excluded_ids,
            )
            if opening_financials["balance_amount"] <= Decimal("0.00") and not include_current_opening:
                continue

            payload.append(
                {
                    "payment_against": PurchaseBankPaymentLine.PaymentAgainst.OPENING_BALANCE,
                    "id": str(opening.id),
                    "invoice_number": "Opening Balance",
                    "date": opening.date,
                    "tenant_id": opening.tenant_id,
                    "net_amount": str(opening_financials["opening_amount"]),
                    "returned_amount": "0.00",
                    "paid_amount": str(opening_financials["paid_amount"]),
                    "balance_amount": str(opening_financials["balance_amount"]),
                    "created_at": opening.created_at.isoformat() if opening.created_at else None,
                }
            )

        return Response({"data": payload})
