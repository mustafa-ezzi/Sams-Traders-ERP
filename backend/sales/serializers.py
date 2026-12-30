import re
from decimal import Decimal

from django.db import IntegrityError, models, transaction
from django.utils.timezone import now
from rest_framework import serializers

from accounts.dimensions import get_user_active_dimension_codes
from accounts.access_control import user_can_access_salesman
from common.tenancy import get_shared_tenant_ids, shared_master_exists
from accounts.models import Account, Dimension
from inventory.party_accounts import resolve_default_payable_account
from inventory.models import Customer, PartyOpeningBalance, Product, ProductStock, Salesman, Warehouse
from inventory.serializers import ProductDetailedSerializer
from sales.models import (
    SalesBankReceipt,
    SalesBankReceiptLine,
    SalesInvoice,
    SalesInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesReturn,
    SalesReturnLine,
    SalesmanCommissionPayment,
    SalesmanCommissionPaymentLine,
)
from sales.services import (
    get_customer_opening_balance_financials,
    get_available_sale_quantity,
    get_sales_invoice_financials,
    get_salesman_commission_financials,
    get_opening_receipt_line_commission_financials,
    get_sales_return_line_metrics,
    quantize_money,
    quantize_percent,
)


class CustomerMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    business_name = serializers.CharField()
    name = serializers.CharField(required=False, allow_blank=True)
    email = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    phone_number = serializers.CharField(required=False, allow_blank=True)
    address = serializers.CharField(required=False, allow_blank=True)


class WarehouseMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()


class SalesmanMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    commission_on_recovery = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)


class SalesInvoiceMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    invoice_number = serializers.CharField()
    date = serializers.DateField()


class SalesOrderMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    order_number = serializers.CharField()
    date = serializers.DateField()


class AccountMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()


class SalesInvoiceLineSerializer(serializers.ModelSerializer):
    product = ProductDetailedSerializer(read_only=True)
    product_id = serializers.UUIDField(write_only=True)
    available_quantity = serializers.SerializerMethodField()

    class Meta:
        model = SalesInvoiceLine
        fields = [
            "id",
            "product",
            "product_id",
            "quantity",
            "rate",
            "amount",
            "discount",
            "total_amount",
            "cost_used",
            "cost_total",
            "profit",
            "available_quantity",
        ]
        read_only_fields = [
            "id",
            "amount",
            "total_amount",
            "cost_used",
            "cost_total",
            "profit",
            "available_quantity",
        ]

    def _get_excluded_ids(self):
        return self.context.get("excluded_sale_line_ids", [])

    def get_available_quantity(self, obj):
        available = get_available_sale_quantity(
            obj.tenant_id,
            obj.invoice.warehouse_id,
            obj.product_id,
            excluded_sale_line_ids=self._get_excluded_ids(),
        )
        return str(available)

    def validate_product_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        if not Product.objects.filter(
            id=value,
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).exists():
            raise serializers.ValidationError("Product not found")
        return value

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than 0")
        return quantize_money(value)

    def validate_rate(self, value):
        if value < 0:
            raise serializers.ValidationError("Rate cannot be negative")
        return quantize_money(value)

    def validate_discount(self, value):
        if value < 0:
            raise serializers.ValidationError("Discount cannot be negative")
        return quantize_money(value)

    def validate(self, attrs):
        quantity = quantize_money(attrs.get("quantity", 0))
        rate = quantize_money(attrs.get("rate", 0))
        discount = quantize_money(attrs.get("discount", 0))
        amount = quantize_money(quantity * rate)

        if discount > amount:
            raise serializers.ValidationError({"discount": "Discount cannot exceed line amount."})

        attrs["amount"] = amount
        attrs["total_amount"] = quantize_money(amount - discount)
        return attrs


class SalesInvoiceSerializer(serializers.ModelSerializer):
    customer = CustomerMiniSerializer(read_only=True)
    customer_id = serializers.UUIDField(write_only=True)
    warehouse = WarehouseMiniSerializer(read_only=True)
    warehouse_id = serializers.UUIDField(write_only=True)
    salesman = SalesmanMiniSerializer(read_only=True)
    salesman_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    sales_order = SalesOrderMiniSerializer(read_only=True)
    sales_order_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    due_date = serializers.DateField(allow_null=True, required=False)
    lines = SalesInvoiceLineSerializer(many=True)
    returned_amount = serializers.SerializerMethodField()
    received_amount = serializers.SerializerMethodField()
    balance_amount = serializers.SerializerMethodField()
    apply_advance = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = SalesInvoice
        fields = [
            "id",
            "invoice_number",
            "dc_number",
            "date",
            "due_date",
            "customer",
            "customer_id",
            "warehouse",
            "warehouse_id",
            "salesman",
            "salesman_id",
            "sales_order",
            "sales_order_id",
            "order_reference",
            "salesman_commission_rate",
            "salesman_commission_amount",
            "remarks",
            "invoice_discount",
            "gross_amount",
            "net_amount",
            "returned_amount",
            "received_amount",
            "balance_amount",
            "apply_advance",
            "lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "invoice_number",
            "order_reference",
            "gross_amount",
            "net_amount",
            "salesman_commission_rate",
            "salesman_commission_amount",
            "created_at",
            "updated_at",
        ]

    def _get_financials(self, obj):
        return get_sales_invoice_financials(obj)

    def get_returned_amount(self, obj):
        return str(self._get_financials(obj)["returned_amount"])

    def get_received_amount(self, obj):
        return str(self._get_financials(obj)["received_amount"])

    def get_balance_amount(self, obj):
        return str(self._get_financials(obj)["balance_amount"])

    def get_fields(self):
        fields = super().get_fields()
        warehouse = self.context.get("warehouse")
        excluded_ids = self.context.get("excluded_sale_line_ids")

        if excluded_ids is None and isinstance(self.instance, SalesInvoice):
            excluded_ids = list(
                self.instance.lines.filter(deleted_at__isnull=True).values_list("id", flat=True)
            )

        # Nested line serializers read root._context (DRF Field.context → root).
        self._context["warehouse"] = warehouse
        self._context["excluded_sale_line_ids"] = excluded_ids or []

        return fields

    def validate_customer_id(self, value):
        if not shared_master_exists(Customer, self.context["request"], value):
            raise serializers.ValidationError("Customer not found")
        return value

    def validate_warehouse_id(self, value):
        if not shared_master_exists(Warehouse, self.context["request"], value):
            raise serializers.ValidationError("Warehouse not found")
        return value

    def validate_salesman_id(self, value):
        if not value:
            return None

        if not shared_master_exists(Salesman, self.context["request"], value):
            raise serializers.ValidationError("Salesman not found")
        if not user_can_access_salesman(self.context["request"].user, value):
            raise serializers.ValidationError("You do not have access to this salesman.")
        return value

    def _sales_order_is_invoiced(self, sales_order_id, exclude_invoice_id=None):
        queryset = SalesInvoice.objects.filter(
            sales_order_id=sales_order_id,
            deleted_at__isnull=True,
        )
        if exclude_invoice_id:
            queryset = queryset.exclude(id=exclude_invoice_id)
        return queryset.exists()

    def validate_sales_order_id(self, value):
        if not value:
            return None

        request = self.context["request"]
        sales_order = SalesOrder.objects.filter(
            id=value,
            tenant_id__in=get_shared_tenant_ids(request),
            deleted_at__isnull=True,
        ).first()
        if not sales_order:
            raise serializers.ValidationError("Sales order not found")

        exclude_id = self.instance.id if self.instance else None
        if self._sales_order_is_invoiced(value, exclude_invoice_id=exclude_id):
            raise serializers.ValidationError("This sales order is already linked to an invoice.")

        return value

    def _calculate_salesman_commission(self, salesman, net_amount):
        if not salesman:
            return Decimal("0.00"), Decimal("0.00")

        rate = quantize_percent(salesman.commission_on_sales)
        if rate <= 0:
            return rate, Decimal("0.00")

        amount = quantize_money((quantize_money(net_amount) * rate) / Decimal("100"))
        return rate, amount

    def validate_invoice_discount(self, value):
        if value < 0:
            raise serializers.ValidationError("Invoice discount cannot be negative")
        return quantize_money(value)

    def validate_lines(self, value):
        if not value:
            raise serializers.ValidationError("At least one product line is required.")
        return value

    def validate(self, attrs):
        warehouse_id = attrs.get("warehouse_id") or getattr(self.instance, "warehouse_id", None)
        tenant_id = self.context["request"].user.tenant_id
        warehouse = Warehouse.objects.filter(
            id=warehouse_id,
            tenant_id__in=get_shared_tenant_ids(self.context["request"]),
            deleted_at__isnull=True,
        ).first()
        if not warehouse:
            raise serializers.ValidationError({"warehouse_id": "Warehouse not found"})
        self.context["warehouse"] = warehouse

        line_items = attrs.get("lines") or []
        seen_products = set()
        gross_amount = Decimal("0.00")

        for line in line_items:
            product_id = str(line["product_id"])
            if product_id in seen_products:
                raise serializers.ValidationError(
                    {"lines": "Each product should appear only once per invoice."}
                )
            seen_products.add(product_id)
            gross_amount += line["total_amount"]

        gross_amount = quantize_money(gross_amount)
        invoice_discount = quantize_money(attrs.get("invoice_discount", Decimal("0.00")))

        if invoice_discount > gross_amount:
            raise serializers.ValidationError(
                {"invoice_discount": "Invoice discount cannot exceed gross amount."}
            )

        attrs["gross_amount"] = gross_amount
        net_amount = quantize_money(gross_amount - invoice_discount)
        attrs["net_amount"] = net_amount

        salesman_id_provided = "salesman_id" in attrs
        salesman_id = attrs.pop("salesman_id", None)
        if salesman_id_provided:
            salesman = (
                Salesman.objects.filter(
                    id=salesman_id,
                    tenant_id__in=get_shared_tenant_ids(self.context["request"]),
                    deleted_at__isnull=True,
                ).first()
                if salesman_id
                else None
            )
            if salesman_id and not salesman:
                raise serializers.ValidationError({"salesman_id": "Salesman not found"})
        else:
            salesman = getattr(self.instance, "salesman", None) if self.instance else None

        rate, amount = self._calculate_salesman_commission(salesman, net_amount)
        attrs["salesman"] = salesman
        attrs["salesman_commission_rate"] = rate
        attrs["salesman_commission_amount"] = amount

        sales_order_id_provided = "sales_order_id" in attrs
        sales_order_id = attrs.pop("sales_order_id", None)
        if sales_order_id_provided:
            sales_order = (
                SalesOrder.objects.filter(
                    id=sales_order_id,
                    tenant_id__in=get_shared_tenant_ids(self.context["request"]),
                    deleted_at__isnull=True,
                ).first()
                if sales_order_id
                else None
            )
            if sales_order_id and not sales_order:
                raise serializers.ValidationError({"sales_order_id": "Sales order not found"})
            attrs["sales_order"] = sales_order
            attrs["order_reference"] = sales_order.order_number if sales_order else ""
        elif self.instance:
            attrs["sales_order"] = getattr(self.instance, "sales_order", None)
            attrs["order_reference"] = self.instance.order_reference or ""

        sales_order = attrs.get("sales_order")
        if sales_order:
            customer_id = attrs.get("customer_id") or getattr(self.instance, "customer_id", None)
            warehouse_id = attrs.get("warehouse_id") or getattr(self.instance, "warehouse_id", None)
            if str(sales_order.customer_id) != str(customer_id):
                raise serializers.ValidationError(
                    {"sales_order_id": "Customer must match the selected sales order."}
                )
            if str(sales_order.warehouse_id) != str(warehouse_id):
                raise serializers.ValidationError(
                    {"sales_order_id": "Warehouse must match the selected sales order."}
                )

        return attrs

    def _generate_invoice_number(self, request):
        tenant_ids = get_shared_tenant_ids(request)
        prefix = "SI - "
        numbers = []
        for invoice_number in SalesInvoice.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            invoice_number__startswith=prefix,
        ).values_list("invoice_number", flat=True):
            match = re.fullmatch(r"SI - (\d+)", invoice_number or "")
            if match:
                numbers.append(int(match.group(1)))

        next_number = (max(numbers) + 1) if numbers else 1
        while True:
            candidate = f"{prefix}{next_number:04d}"
            if not SalesInvoice.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
                invoice_number=candidate,
            ).exists():
                return candidate
            next_number += 1

    def _create_lines(self, invoice, lines_data, tenant_id):
        products_by_id = {
            product.id: product
            for product in Product.objects.filter(
                id__in=[line_data["product_id"] for line_data in lines_data],
                deleted_at__isnull=True,
            )
        }
        for line_data in lines_data:
            product = products_by_id.get(line_data["product_id"])
            SalesInvoiceLine.objects.create(
                tenant_id=product.tenant_id if product else tenant_id,
                invoice=invoice,
                product_id=line_data["product_id"],
                quantity=line_data["quantity"],
                rate=line_data["rate"],
                amount=line_data["amount"],
                discount=line_data["discount"],
                total_amount=line_data["total_amount"],
            )

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        tenant_id = getattr(request, "tenant_id", None) or request.user.tenant_id
        lines_data = validated_data.pop("lines", [])
        customer_id = validated_data.pop("customer_id")
        warehouse_id = validated_data.pop("warehouse_id")
        salesman = validated_data.pop("salesman", None)
        sales_order = validated_data.pop("sales_order", None)
        apply_advance = validated_data.pop("apply_advance", False)

        invoice = SalesInvoice.objects.create(
            tenant_id=tenant_id,
            customer_id=customer_id,
            warehouse_id=warehouse_id,
            salesman=salesman,
            sales_order=sales_order,
            invoice_number=self._generate_invoice_number(request),
            **validated_data,
        )
        self._create_lines(invoice, lines_data, tenant_id)
        from sales.advance import apply_invoice_advance_choice

        apply_invoice_advance_choice(invoice, apply_advance)
        return invoice

    @transaction.atomic
    def update(self, instance, validated_data):
        lines_data = validated_data.pop("lines", [])
        apply_advance = validated_data.pop("apply_advance", False)
        previous_customer_id = instance.customer_id
        instance.customer_id = validated_data.pop("customer_id", instance.customer_id)
        instance.warehouse_id = validated_data.pop("warehouse_id", instance.warehouse_id)
        if "salesman" in validated_data:
            instance.salesman = validated_data.pop("salesman")
        if "sales_order" in validated_data:
            instance.sales_order = validated_data.pop("sales_order")
        if "order_reference" in validated_data:
            instance.order_reference = validated_data.pop("order_reference")
        instance.date = validated_data.get("date", instance.date)
        instance.due_date = validated_data.get("due_date", instance.due_date)
        instance.dc_number = validated_data.get("dc_number", instance.dc_number)
        instance.remarks = validated_data.get("remarks", instance.remarks)
        instance.invoice_discount = validated_data.get("invoice_discount", instance.invoice_discount)
        instance.gross_amount = validated_data.get("gross_amount", instance.gross_amount)
        instance.net_amount = validated_data.get("net_amount", instance.net_amount)
        instance.salesman_commission_rate = validated_data.get(
            "salesman_commission_rate",
            instance.salesman_commission_rate,
        )
        instance.salesman_commission_amount = validated_data.get(
            "salesman_commission_amount",
            instance.salesman_commission_amount,
        )
        instance.save()

        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
        self._create_lines(instance, lines_data, instance.tenant_id)
        from sales.advance import apply_invoice_advance_choice

        apply_invoice_advance_choice(
            instance,
            apply_advance,
            previous_customer_id=previous_customer_id,
        )
        return instance


class SalesOrderLineSerializer(serializers.ModelSerializer):
    product = ProductDetailedSerializer(read_only=True)
    product_id = serializers.UUIDField(write_only=True)

    class Meta:
        model = SalesOrderLine
        fields = [
            "id",
            "product",
            "product_id",
            "quantity",
            "rate",
            "amount",
            "discount",
            "total_amount",
        ]
        read_only_fields = ["id", "amount", "total_amount"]

    def validate_product_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        if not Product.objects.filter(
            id=value,
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).exists():
            raise serializers.ValidationError("Product not found")
        return value

    def validate_quantity(self, value):
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than 0")
        return quantize_money(value)

    def validate_rate(self, value):
        if value < 0:
            raise serializers.ValidationError("Rate cannot be negative")
        return quantize_money(value)

    def validate_discount(self, value):
        if value < 0:
            raise serializers.ValidationError("Discount cannot be negative")
        return quantize_money(value)

    def validate(self, attrs):
        quantity = quantize_money(attrs.get("quantity", 0))
        rate = quantize_money(attrs.get("rate", 0))
        discount = quantize_money(attrs.get("discount", 0))
        amount = quantize_money(quantity * rate)

        if discount > amount:
            raise serializers.ValidationError({"discount": "Discount cannot exceed line amount."})

        attrs["amount"] = amount
        attrs["total_amount"] = quantize_money(amount - discount)
        return attrs


class SalesOrderDropdownOptionSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.business_name")
    is_invoiced = serializers.SerializerMethodField()

    class Meta:
        model = SalesOrder
        fields = ["id", "order_number", "customer_name", "is_invoiced"]

    def get_is_invoiced(self, obj):
        return bool(getattr(obj, "_is_invoiced", False))


class SalesOrderSerializer(serializers.ModelSerializer):
    customer = CustomerMiniSerializer(read_only=True)
    customer_id = serializers.UUIDField(write_only=True)
    warehouse = WarehouseMiniSerializer(read_only=True)
    warehouse_id = serializers.UUIDField(write_only=True)
    salesman = SalesmanMiniSerializer(read_only=True)
    salesman_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    due_date = serializers.DateField(allow_null=True, required=False)
    lines = SalesOrderLineSerializer(many=True)
    is_invoiced = serializers.SerializerMethodField()

    class Meta:
        model = SalesOrder
        fields = [
            "id",
            "order_number",
            "dc_number",
            "date",
            "due_date",
            "customer",
            "customer_id",
            "warehouse",
            "warehouse_id",
            "salesman",
            "salesman_id",
            "salesman_commission_rate",
            "salesman_commission_amount",
            "remarks",
            "order_discount",
            "gross_amount",
            "net_amount",
            "is_invoiced",
            "lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "order_number",
            "gross_amount",
            "net_amount",
            "salesman_commission_rate",
            "salesman_commission_amount",
            "is_invoiced",
            "created_at",
            "updated_at",
        ]

    def get_is_invoiced(self, obj):
        if hasattr(obj, "_is_invoiced"):
            return bool(obj._is_invoiced)
        return obj.invoices.filter(deleted_at__isnull=True).exists()

    def validate_customer_id(self, value):
        if not shared_master_exists(Customer, self.context["request"], value):
            raise serializers.ValidationError("Customer not found")
        return value

    def validate_warehouse_id(self, value):
        if not shared_master_exists(Warehouse, self.context["request"], value):
            raise serializers.ValidationError("Warehouse not found")
        return value

    def validate_salesman_id(self, value):
        if not value:
            return None

        if not shared_master_exists(Salesman, self.context["request"], value):
            raise serializers.ValidationError("Salesman not found")
        if not user_can_access_salesman(self.context["request"].user, value):
            raise serializers.ValidationError("You do not have access to this salesman.")
        return value

    def validate_order_discount(self, value):
        if value < 0:
            raise serializers.ValidationError("Order discount cannot be negative")
        return quantize_money(value)

    def validate_lines(self, value):
        if not value:
            raise serializers.ValidationError("At least one product line is required.")
        return value

    def validate(self, attrs):
        line_items = attrs.get("lines") or []
        seen_products = set()
        gross_amount = Decimal("0.00")

        for line in line_items:
            product_id = str(line["product_id"])
            if product_id in seen_products:
                raise serializers.ValidationError(
                    {"lines": "Each product should appear only once per order."}
                )
            seen_products.add(product_id)
            gross_amount += line["total_amount"]

        gross_amount = quantize_money(gross_amount)
        order_discount = quantize_money(attrs.get("order_discount", Decimal("0.00")))

        if order_discount > gross_amount:
            raise serializers.ValidationError(
                {"order_discount": "Order discount cannot exceed gross amount."}
            )

        attrs["gross_amount"] = gross_amount
        net_amount = quantize_money(gross_amount - order_discount)
        attrs["net_amount"] = net_amount

        salesman_id_provided = "salesman_id" in attrs
        salesman_id = attrs.pop("salesman_id", None)
        if salesman_id_provided:
            salesman = (
                Salesman.objects.filter(
                    id=salesman_id,
                    tenant_id__in=get_shared_tenant_ids(self.context["request"]),
                    deleted_at__isnull=True,
                ).first()
                if salesman_id
                else None
            )
            if salesman_id and not salesman:
                raise serializers.ValidationError({"salesman_id": "Salesman not found"})
        else:
            salesman = getattr(self.instance, "salesman", None) if self.instance else None

        rate, amount = self._calculate_salesman_commission(salesman, net_amount)
        attrs["salesman"] = salesman
        attrs["salesman_commission_rate"] = rate
        attrs["salesman_commission_amount"] = amount
        return attrs

    def _calculate_salesman_commission(self, salesman, net_amount):
        if not salesman:
            return Decimal("0.00"), Decimal("0.00")

        rate = quantize_percent(salesman.commission_on_sales)
        if rate <= 0:
            return rate, Decimal("0.00")

        amount = quantize_money((quantize_money(net_amount) * rate) / Decimal("100"))
        return rate, amount

    def _generate_order_number(self, request):
        tenant_ids = get_shared_tenant_ids(request)
        prefix = "SO - "
        numbers = []
        for order_number in SalesOrder.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            order_number__startswith=prefix,
        ).values_list("order_number", flat=True):
            match = re.fullmatch(r"SO - (\d+)", order_number or "")
            if match:
                numbers.append(int(match.group(1)))

        next_number = (max(numbers) + 1) if numbers else 1
        while True:
            candidate = f"{prefix}{next_number:04d}"
            if not SalesOrder.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
                order_number=candidate,
            ).exists():
                return candidate
            next_number += 1

    def _create_lines(self, order, lines_data, tenant_id):
        for line_data in lines_data:
            SalesOrderLine.objects.create(
                tenant_id=tenant_id,
                sales_order=order,
                product_id=line_data["product_id"],
                quantity=line_data["quantity"],
                rate=line_data["rate"],
                amount=line_data["amount"],
                discount=line_data["discount"],
                total_amount=line_data["total_amount"],
            )

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        tenant_id = getattr(request, "tenant_id", None) or request.user.tenant_id
        lines_data = validated_data.pop("lines", [])
        customer_id = validated_data.pop("customer_id")
        warehouse_id = validated_data.pop("warehouse_id")
        salesman = validated_data.pop("salesman", None)

        order = SalesOrder.objects.create(
            tenant_id=tenant_id,
            customer_id=customer_id,
            warehouse_id=warehouse_id,
            salesman=salesman,
            order_number=self._generate_order_number(request),
            **validated_data,
        )
        self._create_lines(order, lines_data, tenant_id)
        return order

    @transaction.atomic
    def update(self, instance, validated_data):
        if instance.invoices.filter(deleted_at__isnull=True).exists():
            raise serializers.ValidationError(
                "This sales order is already linked to an invoice and cannot be edited."
            )

        lines_data = validated_data.pop("lines", [])
        instance.customer_id = validated_data.pop("customer_id", instance.customer_id)
        instance.warehouse_id = validated_data.pop("warehouse_id", instance.warehouse_id)
        if "salesman" in validated_data:
            instance.salesman = validated_data.pop("salesman")
        instance.date = validated_data.get("date", instance.date)
        instance.due_date = validated_data.get("due_date", instance.due_date)
        instance.dc_number = validated_data.get("dc_number", instance.dc_number)
        instance.remarks = validated_data.get("remarks", instance.remarks)
        instance.order_discount = validated_data.get("order_discount", instance.order_discount)
        instance.gross_amount = validated_data.get("gross_amount", instance.gross_amount)
        instance.net_amount = validated_data.get("net_amount", instance.net_amount)
        instance.salesman_commission_rate = validated_data.get(
            "salesman_commission_rate",
            instance.salesman_commission_rate,
        )
        instance.salesman_commission_amount = validated_data.get(
            "salesman_commission_amount",
            instance.salesman_commission_amount,
        )
        instance.save()

        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
        self._create_lines(instance, lines_data, instance.tenant_id)
        return instance


class SalesReturnInvoiceLinePreviewSerializer(serializers.Serializer):
    sales_invoice_line_id = serializers.UUIDField()
    product_id = serializers.UUIDField()
    product_name = serializers.CharField()
    sold_quantity = serializers.DecimalField(max_digits=14, decimal_places=4)
    return_quantity = serializers.DecimalField(max_digits=14, decimal_places=4)
    unit = serializers.CharField()
    rate = serializers.DecimalField(max_digits=14, decimal_places=4)
    amount = serializers.DecimalField(max_digits=14, decimal_places=4)
    max_return_quantity = serializers.DecimalField(max_digits=14, decimal_places=4)


class SalesReturnLineSerializer(serializers.ModelSerializer):
    product = ProductDetailedSerializer(read_only=True)
    sales_invoice_line_id = serializers.UUIDField(write_only=True)
    sold_quantity = serializers.SerializerMethodField()
    max_return_quantity = serializers.SerializerMethodField()

    class Meta:
        model = SalesReturnLine
        fields = [
            "id",
            "product",
            "sales_invoice_line_id",
            "quantity",
            "rate",
            "amount",
            "sold_quantity",
            "max_return_quantity",
        ]
        read_only_fields = [
            "id",
            "rate",
            "amount",
            "sold_quantity",
            "max_return_quantity",
        ]

    def _editing_sales_return(self):
        """Parent SalesReturn being updated, if any."""
        root = getattr(self, "root", None)
        instance = getattr(root, "instance", None)
        if isinstance(instance, SalesReturn):
            return instance
        return None

    def _get_excluded_ids(self):
        excluded = self.context.get("excluded_return_line_ids")
        if excluded:
            return list(excluded)
        editing = self._editing_sales_return()
        if editing is None:
            return []
        return list(
            editing.lines.filter(deleted_at__isnull=True).values_list("id", flat=True)
        )

    def _get_excluded_sales_return_id(self):
        excluded = self.context.get("excluded_sales_return_id")
        if excluded:
            return excluded
        editing = self._editing_sales_return()
        return editing.id if editing is not None else None

    def _metrics_for(self, invoice_line):
        return get_sales_return_line_metrics(
            invoice_line,
            excluded_return_line_ids=self._get_excluded_ids(),
            excluded_sales_return_id=self._get_excluded_sales_return_id(),
        )

    def get_sold_quantity(self, obj):
        return str(self._metrics_for(obj.sales_invoice_line)["sold_quantity"])

    def get_max_return_quantity(self, obj):
        return str(self._metrics_for(obj.sales_invoice_line)["available_return_quantity"])

    def validate_sales_invoice_line_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        invoice = self.context.get("sales_invoice")

        try:
            invoice_line = SalesInvoiceLine.objects.select_related("invoice", "product").get(
                id=value,
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
                invoice__deleted_at__isnull=True,
            )
        except SalesInvoiceLine.DoesNotExist:
            raise serializers.ValidationError("Sales invoice line not found for this tenant.")

        if invoice and invoice_line.invoice_id != invoice.id:
            raise serializers.ValidationError("Selected invoice line does not belong to the chosen sales invoice.")

        return value

    def validate_quantity(self, value):
        if value < 0:
            raise serializers.ValidationError("Return quantity cannot be negative")
        return quantize_money(value)

    def validate(self, attrs):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        invoice_line = SalesInvoiceLine.objects.select_related("invoice", "product").get(
            id=attrs["sales_invoice_line_id"],
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            invoice__deleted_at__isnull=True,
        )
        metrics = self._metrics_for(invoice_line)
        quantity = quantize_money(attrs.get("quantity", 0))

        if quantity <= 0:
            raise serializers.ValidationError({"quantity": "Return quantity must be greater than 0."})

        if quantity > metrics["available_return_quantity"]:
            raise serializers.ValidationError(
                {
                    "quantity": (
                        "Return quantity cannot exceed the available return quantity "
                        f"({metrics['available_return_quantity']})."
                    )
                }
            )

        attrs["product"] = invoice_line.product
        attrs["product_id"] = invoice_line.product_id
        attrs["sales_invoice_line"] = invoice_line
        attrs["rate"] = quantize_money(invoice_line.rate)
        attrs["amount"] = quantize_money(invoice_line.rate * quantity)
        return attrs


class SalesReturnSerializer(serializers.ModelSerializer):
    customer = CustomerMiniSerializer(read_only=True)
    customer_id = serializers.UUIDField(write_only=True)
    sales_invoice = SalesInvoiceMiniSerializer(read_only=True)
    sales_invoice_id = serializers.UUIDField(write_only=True)
    lines = SalesReturnLineSerializer(many=True)

    class Meta:
        model = SalesReturn
        fields = [
            "id",
            "return_number",
            "date",
            "customer",
            "customer_id",
            "sales_invoice",
            "sales_invoice_id",
            "remarks",
            "gross_amount",
            "lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "return_number",
            "gross_amount",
            "created_at",
            "updated_at",
        ]

    def get_fields(self):
        fields = super().get_fields()

        invoice = self.context.get("sales_invoice")
        excluded_ids = self.context.get("excluded_return_line_ids")
        excluded_return_id = self.context.get("excluded_sales_return_id")

        if isinstance(self.instance, SalesReturn):
            if excluded_ids is None:
                excluded_ids = list(
                    self.instance.lines.filter(deleted_at__isnull=True).values_list(
                        "id", flat=True
                    )
                )
            if excluded_return_id is None:
                excluded_return_id = self.instance.id

        # Nested line serializers read root._context (DRF Field.context → root).
        self._context["sales_invoice"] = invoice
        self._context["excluded_return_line_ids"] = excluded_ids or []
        self._context["excluded_sales_return_id"] = excluded_return_id

        return fields

    def validate_customer_id(self, value):
        if not shared_master_exists(Customer, self.context["request"], value):
            raise serializers.ValidationError("Customer not found")
        return value

    def validate_sales_invoice_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        if not (
            SalesInvoice.objects.filter(id=value, deleted_at__isnull=True)
            .filter(models.Q(tenant_id__in=tenant_ids) | models.Q(lines__tenant_id__in=tenant_ids))
            .distinct()
            .exists()
        ):
            raise serializers.ValidationError("Sales invoice not found")
        return value

    def validate_lines(self, value):
        if not value:
            raise serializers.ValidationError("At least one return line is required.")
        return value

    def validate(self, attrs):
        request = self.context["request"]
        customer_id = attrs.get("customer_id") or getattr(self.instance, "customer_id", None)
        sales_invoice_id = attrs.get("sales_invoice_id") or getattr(self.instance, "sales_invoice_id", None)

        tenant_ids = get_shared_tenant_ids(request)
        sales_invoice = (
            SalesInvoice.objects.select_related("customer", "warehouse")
            .filter(id=sales_invoice_id, deleted_at__isnull=True)
            .filter(models.Q(tenant_id__in=tenant_ids) | models.Q(lines__tenant_id__in=tenant_ids))
            .distinct()
            .first()
        )
        if not sales_invoice:
            raise serializers.ValidationError({"sales_invoice_id": "Sales invoice not found."})
        if not user_can_access_salesman(request.user, sales_invoice.salesman_id):
            raise serializers.ValidationError(
                {"sales_invoice_id": "You do not have access to this salesman's invoice."}
            )

        if sales_invoice.customer_id != customer_id:
            raise serializers.ValidationError(
                {"sales_invoice_id": "Selected sales invoice does not belong to the chosen customer."}
            )

        self.context["sales_invoice"] = sales_invoice
        lines = attrs.get("lines") or []
        seen_invoice_lines = set()
        gross_amount = Decimal("0.00")

        for line in lines:
            invoice_line_id = str(line["sales_invoice_line"].id)
            if line["sales_invoice_line"].invoice_id != sales_invoice.id:
                raise serializers.ValidationError(
                    {"lines": "Each return line must belong to the selected sales invoice."}
                )
            if invoice_line_id in seen_invoice_lines:
                raise serializers.ValidationError(
                    {"lines": "Each invoice line should appear only once per sales return."}
                )
            seen_invoice_lines.add(invoice_line_id)
            gross_amount += line["amount"]

        attrs["gross_amount"] = quantize_money(gross_amount)
        return attrs

    def _generate_return_number(self, tenant_id):
        count = SalesReturn.objects.filter(tenant_id=tenant_id).count() + 1
        return f"SRET-{count:05d}"

    def _create_lines(self, sales_return, lines_data, tenant_id):
        for line_data in lines_data:
            SalesReturnLine.objects.create(
                tenant_id=line_data["product"].tenant_id,
                sales_return=sales_return,
                sales_invoice_line=line_data["sales_invoice_line"],
                product_id=line_data["product_id"],
                quantity=line_data["quantity"],
                rate=line_data["rate"],
                amount=line_data["amount"],
            )

    @transaction.atomic
    def create(self, validated_data):
        tenant_id = self.context["request"].user.tenant_id
        lines_data = validated_data.pop("lines", [])
        customer_id = validated_data.pop("customer_id")
        sales_invoice_id = validated_data.pop("sales_invoice_id")

        sales_return = SalesReturn.objects.create(
            tenant_id=tenant_id,
            customer_id=customer_id,
            sales_invoice_id=sales_invoice_id,
            return_number=self._generate_return_number(tenant_id),
            **validated_data,
        )
        self._create_lines(sales_return, lines_data, tenant_id)
        return sales_return

    @transaction.atomic
    def update(self, instance, validated_data):
        lines_data = validated_data.pop("lines", [])
        instance.customer_id = validated_data.pop("customer_id", instance.customer_id)
        instance.sales_invoice_id = validated_data.pop("sales_invoice_id", instance.sales_invoice_id)
        instance.date = validated_data.get("date", instance.date)
        instance.remarks = validated_data.get("remarks", instance.remarks)
        instance.gross_amount = validated_data.get("gross_amount", instance.gross_amount)
        instance.save()

        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
        self._create_lines(instance, lines_data, instance.tenant_id)
        return instance


class SalesBankReceiptLineSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True, required=False)
    customer = CustomerMiniSerializer(read_only=True, required=False)
    customer_id = serializers.UUIDField(write_only=True)
    receipt_against = serializers.ChoiceField(
        choices=SalesBankReceiptLine.ReceiptAgainst.choices,
        required=False,
        default=SalesBankReceiptLine.ReceiptAgainst.INVOICE,
    )
    sales_invoice = SalesInvoiceMiniSerializer(read_only=True, required=False)
    sales_invoice_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    party_opening_balance_id = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
    )
    salesman = SalesmanMiniSerializer(read_only=True, required=False)
    salesman_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    tenant_id = serializers.CharField()
    dimension_name = serializers.SerializerMethodField()
    bank_account = AccountMiniSerializer(read_only=True, required=False)
    bank_account_id = serializers.UUIDField(write_only=True)
    amount = serializers.DecimalField(max_digits=14, decimal_places=4)
    recovery_commission_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        read_only=True,
        required=False,
    )
    recovery_commission_amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        read_only=True,
        required=False,
    )
    reference_label = serializers.SerializerMethodField()

    def get_dimension_name(self, obj):
        dimension = Dimension.objects.filter(code=obj.tenant_id).first()
        return dimension.name if dimension else obj.tenant_id

    def get_reference_label(self, obj):
        if getattr(obj, "receipt_against", None) == SalesBankReceiptLine.ReceiptAgainst.OPENING_BALANCE:
            return "Opening Balance"
        if getattr(obj, "receipt_against", None) == SalesBankReceiptLine.ReceiptAgainst.ADVANCE:
            return "Advance"
        invoice = getattr(obj, "sales_invoice", None)
        return invoice.invoice_number if invoice else ""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["customer_id"] = str(instance.customer_id)
        data["sales_invoice_id"] = (
            str(instance.sales_invoice_id) if instance.sales_invoice_id else None
        )
        data["party_opening_balance_id"] = (
            str(instance.party_opening_balance_id)
            if instance.party_opening_balance_id
            else None
        )
        data["salesman_id"] = str(instance.salesman_id) if instance.salesman_id else None
        data["bank_account_id"] = str(instance.bank_account_id)
        data["tenant_id"] = instance.tenant_id
        data["recovery_commission_rate"] = str(instance.recovery_commission_rate)
        data["recovery_commission_amount"] = str(instance.recovery_commission_amount)
        return data

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Line amount must be greater than 0")
        return quantize_money(value)


class SalesBankReceiptSerializer(serializers.ModelSerializer):
    lines = SalesBankReceiptLineSerializer(many=True)
    line_count = serializers.SerializerMethodField()
    customer_summary = serializers.SerializerMethodField()
    reference_summary = serializers.SerializerMethodField()
    bank_summary = serializers.SerializerMethodField()
    dimension_summary = serializers.SerializerMethodField()
    recovery_commission_amount = serializers.SerializerMethodField()

    class Meta:
        model = SalesBankReceipt
        fields = [
            "id",
            "receipt_number",
            "tenant_id",
            "date",
            "amount",
            "remarks",
            "lines",
            "line_count",
            "customer_summary",
            "reference_summary",
            "bank_summary",
            "dimension_summary",
            "recovery_commission_amount",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "receipt_number",
            "tenant_id",
            "amount",
            "line_count",
            "customer_summary",
            "reference_summary",
            "bank_summary",
            "dimension_summary",
            "recovery_commission_amount",
            "created_at",
            "updated_at",
        ]

    def get_line_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "lines" in obj._prefetched_objects_cache:
            return len([line for line in obj.lines.all() if line.deleted_at is None])
        return obj.lines.filter(deleted_at__isnull=True).count()

    def get_customer_summary(self, obj):
        names = []
        seen = set()
        for line in obj.lines.filter(deleted_at__isnull=True).select_related("customer"):
            name = line.customer.business_name or line.customer.name
            if name not in seen:
                seen.add(name)
                names.append(name)
        if not names:
            return ""
        if len(names) == 1:
            return names[0]
        return f"{names[0]} +{len(names) - 1}"

    def get_reference_summary(self, obj):
        labels = []
        for line in obj.lines.filter(deleted_at__isnull=True).select_related("sales_invoice"):
            if line.receipt_against == SalesBankReceiptLine.ReceiptAgainst.OPENING_BALANCE:
                labels.append("Opening Balance")
            elif line.receipt_against == SalesBankReceiptLine.ReceiptAgainst.ADVANCE:
                labels.append("Advance")
            elif line.sales_invoice_id:
                labels.append(line.sales_invoice.invoice_number)
        if not labels:
            return ""
        if len(labels) == 1:
            return labels[0]
        return f"{labels[0]} +{len(labels) - 1}"

    def get_bank_summary(self, obj):
        labels = []
        seen = set()
        for line in obj.lines.filter(deleted_at__isnull=True).select_related("bank_account"):
            if not line.bank_account_id:
                continue
            label = f"{line.bank_account.code} - {line.bank_account.name}"
            if label not in seen:
                seen.add(label)
                labels.append(label)
        if not labels:
            return ""
        if len(labels) == 1:
            return labels[0]
        return f"{labels[0]} +{len(labels) - 1}"

    def get_dimension_summary(self, obj):
        codes = []
        seen = set()
        for line in obj.lines.filter(deleted_at__isnull=True):
            if line.tenant_id and line.tenant_id not in seen:
                seen.add(line.tenant_id)
                codes.append(line.tenant_id)
        if not codes:
            return obj.tenant_id or ""
        names = {
            row.code: row.name
            for row in Dimension.objects.filter(code__in=codes)
        }
        labels = [names.get(code, code) for code in codes]
        if len(labels) == 1:
            return labels[0]
        return f"{labels[0]} +{len(labels) - 1}"

    def get_recovery_commission_amount(self, obj):
        total = Decimal("0.00")
        for line in obj.lines.filter(deleted_at__isnull=True):
            total += quantize_money(line.recovery_commission_amount)
        return str(quantize_money(total))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["lines"] = SalesBankReceiptLineSerializer(
            instance.lines.filter(deleted_at__isnull=True).select_related(
                "customer",
                "sales_invoice",
                "salesman",
                "bank_account",
            ),
            many=True,
        ).data
        return data

    def _allowed_dimension_codes(self):
        request = self.context["request"]
        tenant_ids = get_user_active_dimension_codes(request.user)
        current = getattr(request, "tenant_id", "") or request.user.tenant_id
        if current and current not in tenant_ids:
            tenant_ids.append(current)
        return tenant_ids

    def _validate_bank_account(self, bank_account_id, tenant_id, index):
        try:
            account = Account.objects.get(
                id=bank_account_id,
                tenant_id=tenant_id,
                deleted_at__isnull=True,
            )
        except Account.DoesNotExist:
            raise serializers.ValidationError(
                {
                    "lines": {
                        index: {
                            "bank_account_id": (
                                "Bank account not found for the selected dimension."
                            )
                        }
                    }
                }
            )

        if not account.is_active:
            raise serializers.ValidationError(
                {"lines": {index: {"bank_account_id": "Selected bank account is inactive"}}}
            )
        if not account.is_postable:
            raise serializers.ValidationError(
                {
                    "lines": {
                        index: {
                            "bank_account_id": "Selected bank account must be postable"
                        }
                    }
                }
            )
        if account.account_group != Account.AccountGroup.ASSET:
            raise serializers.ValidationError(
                {
                    "lines": {
                        index: {
                            "bank_account_id": (
                                "Selected bank account must belong to asset group"
                            )
                        }
                    }
                }
            )
        if account.account_type != Account.AccountType.BANK:
            raise serializers.ValidationError(
                {
                    "lines": {
                        index: {
                            "bank_account_id": (
                                "Selected account must have account type BANK"
                            )
                        }
                    }
                }
            )
        return account

    def _validate_lines(self, lines_data):
        request = self.context["request"]
        tenant_ids = get_shared_tenant_ids(request)
        allowed_dimensions = self._allowed_dimension_codes()
        excluded_receipt_ids = [self.instance.id] if self.instance else []
        invoice_allocated = {}
        opening_allocated = {}
        prepared_lines = []

        if not lines_data:
            raise serializers.ValidationError({"lines": "At least one payment line is required."})

        for index, line in enumerate(lines_data):
            customer_id = line.get("customer_id")
            if not shared_master_exists(Customer, request, customer_id):
                raise serializers.ValidationError(
                    {"lines": {index: {"customer_id": "Customer not found"}}}
                )

            line_tenant_id = (line.get("tenant_id") or "").strip()
            if not line_tenant_id:
                raise serializers.ValidationError(
                    {"lines": {index: {"tenant_id": "Dimension is required."}}}
                )
            if line_tenant_id not in allowed_dimensions:
                raise serializers.ValidationError(
                    {"lines": {index: {"tenant_id": "Dimension not found"}}}
                )

            bank_account_id = line.get("bank_account_id")
            if not bank_account_id:
                raise serializers.ValidationError(
                    {"lines": {index: {"bank_account_id": "Bank is required."}}}
                )
            self._validate_bank_account(bank_account_id, line_tenant_id, index)

            receipt_against = line.get(
                "receipt_against",
                SalesBankReceiptLine.ReceiptAgainst.INVOICE,
            )
            sales_invoice_id = line.get("sales_invoice_id")
            party_opening_balance_id = line.get("party_opening_balance_id")
            salesman_id = line.get("salesman_id")
            amount = quantize_money(line.get("amount", Decimal("0.00")))

            sales_invoice = None
            opening_balance = None

            if receipt_against == SalesBankReceiptLine.ReceiptAgainst.ADVANCE:
                sales_invoice_id = None
                party_opening_balance_id = None
            elif receipt_against == SalesBankReceiptLine.ReceiptAgainst.OPENING_BALANCE:
                if not party_opening_balance_id:
                    raise serializers.ValidationError(
                        {"lines": {index: {"party_opening_balance_id": "Opening balance is required."}}}
                    )
                opening_balance = PartyOpeningBalance.objects.select_related("customer").filter(
                    id=party_opening_balance_id,
                    tenant_id__in=tenant_ids,
                    party_type=PartyOpeningBalance.PartyType.CUSTOMER,
                    deleted_at__isnull=True,
                ).first()
                if not opening_balance:
                    raise serializers.ValidationError(
                        {"lines": {index: {"party_opening_balance_id": "Opening balance not found."}}}
                    )
                if opening_balance.customer_id != customer_id:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "party_opening_balance_id": (
                                        "Opening balance does not belong to the chosen customer."
                                    )
                                }
                            }
                        }
                    )
                if opening_balance.tenant_id != line_tenant_id:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "tenant_id": (
                                        "Dimension must match the opening balance dimension."
                                    )
                                }
                            }
                        }
                    )
                financials = get_customer_opening_balance_financials(
                    opening_balance,
                    excluded_receipt_ids=excluded_receipt_ids,
                )
                already = opening_allocated.get(str(opening_balance.id), Decimal("0.00"))
                if amount + already > financials["balance_amount"]:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "amount": (
                                        "Receipt amount cannot exceed opening balance "
                                        f"({financials['balance_amount']})."
                                    )
                                }
                            }
                        }
                    )
                opening_allocated[str(opening_balance.id)] = already + amount
                sales_invoice_id = None
            else:
                if not sales_invoice_id:
                    raise serializers.ValidationError(
                        {"lines": {index: {"sales_invoice_id": "Sales invoice is required."}}}
                    )
                sales_invoice = (
                    SalesInvoice.objects.select_related("customer", "salesman")
                    .filter(id=sales_invoice_id, deleted_at__isnull=True)
                    .filter(
                        models.Q(tenant_id__in=tenant_ids) | models.Q(lines__tenant_id__in=tenant_ids)
                    )
                    .distinct()
                    .first()
                )
                if not sales_invoice:
                    raise serializers.ValidationError(
                        {"lines": {index: {"sales_invoice_id": "Sales invoice not found."}}}
                    )
                if sales_invoice.customer_id != customer_id:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "sales_invoice_id": (
                                        "Selected sales invoice does not belong to the chosen customer."
                                    )
                                }
                            }
                        }
                    )
                if not user_can_access_salesman(request.user, sales_invoice.salesman_id):
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "sales_invoice_id": (
                                        "You do not have access to this salesman's invoice."
                                    )
                                }
                            }
                        }
                    )
                has_dimension_share = sales_invoice.lines.filter(
                    tenant_id=line_tenant_id,
                    deleted_at__isnull=True,
                ).exists()
                if not has_dimension_share:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "tenant_id": (
                                        "Selected dimension has no product share on this invoice."
                                    )
                                }
                            }
                        }
                    )
                financials = get_sales_invoice_financials(
                    sales_invoice,
                    excluded_receipt_ids=excluded_receipt_ids,
                    tenant_id=line_tenant_id,
                )
                allocation_key = f"{sales_invoice.id}:{line_tenant_id}"
                already = invoice_allocated.get(allocation_key, Decimal("0.00"))
                if amount + already > financials["balance_amount"]:
                    raise serializers.ValidationError(
                        {
                            "lines": {
                                index: {
                                    "amount": (
                                        "Receipt amount cannot exceed this dimension's "
                                        f"invoice balance ({financials['balance_amount']})."
                                    )
                                }
                            }
                        }
                    )
                invoice_allocated[allocation_key] = already + amount
                if not salesman_id:
                    salesman_id = sales_invoice.salesman_id
                party_opening_balance_id = None

            salesman = None
            if salesman_id:
                salesman = Salesman.objects.filter(
                    id=salesman_id,
                    tenant_id__in=tenant_ids,
                    deleted_at__isnull=True,
                ).first()
                if not salesman:
                    raise serializers.ValidationError(
                        {"lines": {index: {"salesman_id": "Salesman not found."}}}
                    )
                if not user_can_access_salesman(request.user, salesman.id):
                    raise serializers.ValidationError(
                        {"lines": {index: {"salesman_id": "You do not have access to this salesman."}}}
                    )

            recovery_rate = (
                quantize_percent(salesman.commission_on_recovery) if salesman else Decimal("0.00")
            )
            recovery_amount = (
                quantize_money((amount * recovery_rate) / Decimal("100"))
                if recovery_rate > 0
                else Decimal("0.00")
            )

            prepared_lines.append(
                {
                    "tenant_id": line_tenant_id,
                    "customer_id": customer_id,
                    "receipt_against": receipt_against,
                    "sales_invoice_id": sales_invoice_id,
                    "party_opening_balance_id": party_opening_balance_id,
                    "salesman_id": salesman_id,
                    "bank_account_id": bank_account_id,
                    "amount": amount,
                    "recovery_commission_rate": recovery_rate,
                    "recovery_commission_amount": recovery_amount,
                }
            )

        return prepared_lines

    def validate(self, attrs):
        lines_data = attrs.get("lines")
        if lines_data is None and self.instance:
            raise serializers.ValidationError({"lines": "Payment lines are required."})
        attrs["lines"] = self._validate_lines(lines_data or [])
        attrs["amount"] = quantize_money(
            sum((line["amount"] for line in attrs["lines"]), Decimal("0.00"))
        )
        return attrs

    def _generate_receipt_number(self, tenant_id):
        prefix = "SBR-"
        numbers = []
        for receipt_number in SalesBankReceipt.objects.filter(
            tenant_id=tenant_id,
            receipt_number__startswith=prefix,
        ).values_list("receipt_number", flat=True):
            match = re.fullmatch(r"SBR-(\d+)", receipt_number or "")
            if match:
                numbers.append(int(match.group(1)))

        next_number = (max(numbers) + 1) if numbers else 1
        while True:
            candidate = f"{prefix}{next_number:05d}"
            if not SalesBankReceipt.objects.filter(
                tenant_id=tenant_id,
                receipt_number=candidate,
            ).exists():
                return candidate
            next_number += 1

    def _create_lines(self, receipt, lines_data):
        for line_data in lines_data:
            SalesBankReceiptLine.objects.create(
                receipt=receipt,
                **line_data,
            )

    @transaction.atomic
    def create(self, validated_data):
        lines_data = validated_data.pop("lines")
        tenant_id = lines_data[0]["tenant_id"]
        last_error = None
        for _ in range(8):
            try:
                with transaction.atomic():
                    receipt = SalesBankReceipt.objects.create(
                        tenant_id=tenant_id,
                        receipt_number=self._generate_receipt_number(tenant_id),
                        **validated_data,
                    )
                    self._create_lines(receipt, lines_data)
                    return receipt
            except IntegrityError as exc:
                message = str(exc).lower()
                if "unique_active_sales_bank_receipt_number_per_tenant" not in message:
                    raise
                last_error = exc
                continue
        raise serializers.ValidationError(
            {
                "receipt_number": (
                    "Could not allocate a unique receipt number. Try again."
                )
            }
        ) from last_error

    @transaction.atomic
    def update(self, instance, validated_data):
        from sales.advance import (
            clear_receipt_advance_allocations,
            get_receipt_advance_allocated,
            rebind_receipt_advance_allocations,
            snapshot_receipt_advance_allocations,
        )

        lines_data = validated_data.pop("lines")
        previous_allocations = snapshot_receipt_advance_allocations(instance)
        allocated_amount = get_receipt_advance_allocated(instance)
        new_advance_amount = quantize_money(
            sum(
                (
                    line["amount"]
                    for line in lines_data
                    if line.get("receipt_against")
                    == SalesBankReceiptLine.ReceiptAgainst.ADVANCE
                ),
                Decimal("0.00"),
            )
        )
        if allocated_amount > 0 and new_advance_amount < allocated_amount:
            raise serializers.ValidationError(
                {
                    "lines": (
                        "Advance amount cannot be less than the amount already "
                        f"applied to invoices ({allocated_amount})."
                    )
                }
            )
        instance.tenant_id = lines_data[0]["tenant_id"]
        instance.date = validated_data.get("date", instance.date)
        instance.amount = validated_data.get("amount", instance.amount)
        instance.remarks = validated_data.get("remarks", instance.remarks)
        instance.save()
        clear_receipt_advance_allocations(instance)
        instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
        self._create_lines(instance, lines_data)
        rebind_receipt_advance_allocations(instance, previous_allocations)
        return instance


class SalesmanCommissionPaymentLineSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    sales_invoice = SalesInvoiceMiniSerializer(read_only=True, allow_null=True)
    sales_invoice_id = serializers.UUIDField(write_only=True, required=False)
    receipt_line_id = serializers.UUIDField(write_only=True, required=False)
    receipt_line = serializers.SerializerMethodField()
    line_kind = serializers.SerializerMethodField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=4)

    def get_line_kind(self, obj):
        if getattr(obj, "receipt_line_id", None):
            return "OPENING_BALANCE"
        return "INVOICE"

    def get_receipt_line(self, obj):
        receipt_line = getattr(obj, "receipt_line", None)
        if not receipt_line:
            return None
        customer = getattr(receipt_line, "customer", None)
        receipt = getattr(receipt_line, "receipt", None)
        return {
            "id": str(receipt_line.id),
            "receipt_number": receipt.receipt_number if receipt else "",
            "date": receipt.date.isoformat() if receipt and receipt.date else "",
            "customer_name": (
                (customer.business_name or customer.name or "") if customer else ""
            ),
        }


class SalesmanCommissionPaymentSerializer(serializers.ModelSerializer):
    salesman = SalesmanMiniSerializer(read_only=True)
    salesman_id = serializers.UUIDField(write_only=True)
    sales_invoice = SalesInvoiceMiniSerializer(read_only=True)
    sales_invoice_id = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
    )
    payable_account = AccountMiniSerializer(read_only=True)
    payment_account = AccountMiniSerializer(read_only=True)
    payment_account_id = serializers.UUIDField(
        write_only=True,
        required=False,
        allow_null=True,
    )
    lines = SalesmanCommissionPaymentLineSerializer(many=True, required=False)
    invoice_count = serializers.SerializerMethodField()
    opening_balance_amount = serializers.SerializerMethodField()
    is_paid = serializers.SerializerMethodField()
    commission_amount = serializers.SerializerMethodField()
    commission_paid_amount = serializers.SerializerMethodField()
    commission_pending_amount = serializers.SerializerMethodField()

    class Meta:
        model = SalesmanCommissionPayment
        fields = [
            "id",
            "voucher_number",
            "date",
            "salesman",
            "salesman_id",
            "sales_invoice",
            "sales_invoice_id",
            "payable_account",
            "payment_account",
            "payment_account_id",
            "payment",
            "paid_amount",
            "paid_date",
            "is_paid",
            "remarks",
            "lines",
            "invoice_count",
            "opening_balance_amount",
            "commission_amount",
            "commission_paid_amount",
            "commission_pending_amount",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "voucher_number",
            "payable_account",
            "payment_account",
            "paid_amount",
            "is_paid",
            "invoice_count",
            "opening_balance_amount",
            "commission_amount",
            "commission_paid_amount",
            "commission_pending_amount",
            "created_at",
            "updated_at",
        ]

    def get_opening_balance_amount(self, obj):
        total = Decimal("0.00")
        for line in self._active_lines(obj):
            if line.receipt_line_id:
                total = quantize_money(total + (line.amount or Decimal("0.00")))
        return str(total)

    def get_is_paid(self, obj):
        paid = quantize_money(getattr(obj, "paid_amount", None) or Decimal("0.00"))
        total = quantize_money(obj.payment or Decimal("0.00"))
        return paid >= total > Decimal("0.00")

    def get_invoice_count(self, obj):
        lines = getattr(obj, "_prefetched_objects_cache", {}).get("lines")
        if lines is not None:
            return len(
                [
                    line
                    for line in lines
                    if line.deleted_at is None and line.sales_invoice_id
                ]
            )
        return obj.lines.filter(
            deleted_at__isnull=True, sales_invoice_id__isnull=False
        ).count() or (1 if obj.sales_invoice_id else 0)

    def _active_lines(self, obj):
        lines = getattr(obj, "_prefetched_objects_cache", {}).get("lines")
        if lines is not None:
            return [line for line in lines if line.deleted_at is None]
        return list(
            obj.lines.filter(deleted_at__isnull=True).select_related(
                "sales_invoice",
                "receipt_line",
                "receipt_line__receipt",
                "receipt_line__customer",
            )
        )

    def _get_financials(self, obj):
        excluded_ids = [obj.id] if obj and obj.pk else []
        active_lines = self._active_lines(obj)
        if active_lines:
            commission = Decimal("0.00")
            paid = Decimal("0.00")
            pending = Decimal("0.00")
            for line in active_lines:
                if line.receipt_line_id:
                    financials = get_opening_receipt_line_commission_financials(
                        line.receipt_line,
                        excluded_payment_ids=excluded_ids,
                    )
                elif line.sales_invoice_id:
                    financials = get_salesman_commission_financials(
                        line.sales_invoice,
                        salesman_id=obj.salesman_id,
                        excluded_payment_ids=excluded_ids,
                    )
                else:
                    continue
                commission = quantize_money(commission + financials["commission_amount"])
                paid = quantize_money(paid + financials["paid_amount"])
                pending = quantize_money(pending + financials["pending_amount"])
            return {
                "commission_amount": commission,
                "paid_amount": paid,
                "pending_amount": pending,
            }
        if obj.sales_invoice_id:
            return get_salesman_commission_financials(
                obj.sales_invoice,
                salesman_id=obj.salesman_id,
                excluded_payment_ids=excluded_ids,
            )
        return {
            "commission_amount": Decimal("0.00"),
            "paid_amount": Decimal("0.00"),
            "pending_amount": Decimal("0.00"),
        }

    def get_commission_amount(self, obj):
        """Total commission on the invoices covered by this voucher (context only)."""
        return str(self._get_financials(obj)["commission_amount"])

    def get_commission_paid_amount(self, obj):
        """How much of this voucher has been settled from bank/cash."""
        return str(
            quantize_money(getattr(obj, "paid_amount", None) or Decimal("0.00"))
        )

    def get_commission_pending_amount(self, obj):
        """Voucher balance still to pay: voucher amount minus settled amount."""
        total = quantize_money(obj.payment or Decimal("0.00"))
        paid = quantize_money(getattr(obj, "paid_amount", None) or Decimal("0.00"))
        return str(max(quantize_money(total - paid), Decimal("0.00")))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        active_lines = (
            instance.lines.filter(deleted_at__isnull=True)
            .select_related(
                "sales_invoice",
                "receipt_line",
                "receipt_line__receipt",
                "receipt_line__customer",
            )
            .order_by("created_at")
        )
        data["lines"] = SalesmanCommissionPaymentLineSerializer(
            active_lines,
            many=True,
        ).data
        return data

    def validate_salesman_id(self, value):
        if not shared_master_exists(Salesman, self.context["request"], value):
            raise serializers.ValidationError("Salesman not found")
        if not user_can_access_salesman(self.context["request"].user, value):
            raise serializers.ValidationError("You do not have access to this salesman.")
        return value

    def validate_sales_invoice_id(self, value):
        if value in (None, ""):
            return None
        if not shared_master_exists(SalesInvoice, self.context["request"], value):
            raise serializers.ValidationError("Sales invoice not found")
        return value

    def validate_payment(self, value):
        if value <= 0:
            raise serializers.ValidationError("Payment must be greater than 0")
        return quantize_money(value)

    def validate_payment_account_id(self, value):
        if value in (None, ""):
            return None
        request = self.context["request"]
        tenant_ids = get_user_active_dimension_codes(request.user)
        current = getattr(request, "tenant_id", "") or request.user.tenant_id
        if current and current not in tenant_ids:
            tenant_ids.append(current)
        try:
            account = Account.objects.get(
                id=value,
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
        except Account.DoesNotExist:
            raise serializers.ValidationError("Payment account not found")

        if not account.is_active:
            raise serializers.ValidationError("Selected payment account is inactive")
        if not account.is_postable:
            raise serializers.ValidationError("Selected payment account must be postable")
        if account.account_group != Account.AccountGroup.ASSET:
            raise serializers.ValidationError("Selected payment account must belong to asset group")
        if account.account_type not in [Account.AccountType.BANK, Account.AccountType.CASH]:
            raise serializers.ValidationError("Selected account must have account type BANK or CASH")

        return value

    def validate(self, attrs):
        request = self.context["request"]
        salesman_id = attrs.get("salesman_id") or getattr(self.instance, "salesman_id", None)
        sales_invoice_id = attrs.get("sales_invoice_id", None)
        if sales_invoice_id is None and self.instance:
            sales_invoice_id = self.instance.sales_invoice_id
        lines_data = attrs.get("lines")
        voucher_date = attrs.get("date") or getattr(self.instance, "date", None)

        payment_account_id = (
            attrs["payment_account_id"]
            if "payment_account_id" in attrs
            else getattr(self.instance, "payment_account_id", None)
        )
        paid_date = (
            attrs["paid_date"]
            if "paid_date" in attrs
            else getattr(self.instance, "paid_date", None)
        )
        if payment_account_id and not paid_date:
            attrs["paid_date"] = voucher_date
            paid_date = voucher_date
        if paid_date and voucher_date and paid_date < voucher_date:
            raise serializers.ValidationError(
                {"paid_date": "Payment date cannot be before the voucher date."}
            )
        if not payment_account_id:
            attrs["paid_date"] = None

        # Multi-line payload (generate / bulk).
        if lines_data is not None:
            if not lines_data:
                raise serializers.ValidationError({"lines": "At least one commission line is required."})
            resolved_lines = []
            total_payment = Decimal("0.00")
            excluded_ids = [self.instance.id] if self.instance else []
            scope_tenant = (
                getattr(request, "tenant_id", None) or request.user.tenant_id
            )
            from sales.models import SalesBankReceiptLine

            for line in lines_data:
                invoice_id = line.get("sales_invoice_id")
                receipt_line_id = line.get("receipt_line_id")
                amount = quantize_money(line.get("amount") or Decimal("0.00"))
                if amount <= 0:
                    raise serializers.ValidationError(
                        {"lines": "Each line amount must be greater than 0."}
                    )
                if receipt_line_id:
                    receipt_line = (
                        SalesBankReceiptLine.objects.select_related(
                            "receipt", "customer", "party_opening_balance"
                        )
                        .filter(
                            id=receipt_line_id,
                            deleted_at__isnull=True,
                            receipt__deleted_at__isnull=True,
                            salesman_id=salesman_id,
                            receipt_against=SalesBankReceiptLine.ReceiptAgainst.OPENING_BALANCE,
                        )
                        .first()
                    )
                    if not receipt_line:
                        raise serializers.ValidationError(
                            {"lines": "Opening balance receipt line not found."}
                        )
                    financials = get_opening_receipt_line_commission_financials(
                        receipt_line,
                        excluded_payment_ids=excluded_ids,
                    )
                    if amount > financials["pending_amount"]:
                        raise serializers.ValidationError(
                            {
                                "lines": (
                                    "Opening balance amount exceeds pending commission "
                                    f"({financials['pending_amount']})."
                                )
                            }
                        )
                    resolved_lines.append(
                        {
                            "sales_invoice": None,
                            "receipt_line": receipt_line,
                            "amount": amount,
                        }
                    )
                    total_payment = quantize_money(total_payment + amount)
                    continue

                sales_invoice = SalesInvoice.objects.select_related("salesman").filter(
                    id=invoice_id,
                    tenant_id__in=get_shared_tenant_ids(request),
                    deleted_at__isnull=True,
                ).first()
                if not sales_invoice:
                    raise serializers.ValidationError({"lines": "Sales invoice not found."})
                if sales_invoice.salesman_id and sales_invoice.salesman_id != salesman_id:
                    # Recovery-only invoices may have a different invoice salesman;
                    # still allow when commission pending exists for this salesman.
                    pass
                financials = get_salesman_commission_financials(
                    sales_invoice,
                    salesman_id=salesman_id,
                    excluded_payment_ids=excluded_ids,
                    tenant_id=scope_tenant,
                )
                if amount > financials["pending_amount"]:
                    raise serializers.ValidationError(
                        {
                            "lines": (
                                f"Amount for {sales_invoice.invoice_number} exceeds pending "
                                f"commission ({financials['pending_amount']})."
                            )
                        }
                    )
                resolved_lines.append(
                    {
                        "sales_invoice": sales_invoice,
                        "receipt_line": None,
                        "amount": amount,
                    }
                )
                total_payment = quantize_money(total_payment + amount)

            attrs["payment"] = total_payment
            first_invoice = next(
                (line["sales_invoice"] for line in resolved_lines if line.get("sales_invoice")),
                None,
            )
            attrs["sales_invoice_id"] = first_invoice.id if first_invoice else None
            self.context["resolved_lines"] = resolved_lines
            return attrs

        # Single-invoice create/update (manual form).
        if not sales_invoice_id:
            raise serializers.ValidationError({"sales_invoice_id": "Sales invoice is required."})

        sales_invoice = SalesInvoice.objects.select_related("salesman").filter(
            id=sales_invoice_id,
            tenant_id__in=get_shared_tenant_ids(request),
            deleted_at__isnull=True,
        ).first()
        if not sales_invoice:
            raise serializers.ValidationError({"sales_invoice_id": "Sales invoice not found."})
        if not user_can_access_salesman(request.user, salesman_id):
            raise serializers.ValidationError(
                {"sales_invoice_id": "You do not have access to this salesman's invoice."}
            )

        payment = attrs.get("payment", getattr(self.instance, "payment", Decimal("0.00")))
        excluded_ids = [self.instance.id] if self.instance else []
        scope_tenant = getattr(request, "tenant_id", None) or request.user.tenant_id
        financials = get_salesman_commission_financials(
            sales_invoice,
            salesman_id=salesman_id,
            excluded_payment_ids=excluded_ids,
            tenant_id=scope_tenant,
        )
        if payment > financials["pending_amount"]:
            raise serializers.ValidationError(
                {
                    "payment": (
                        "Payment cannot exceed pending commission "
                        f"({financials['pending_amount']})."
                    )
                }
            )

        self.context["sales_invoice"] = sales_invoice
        self.context["resolved_lines"] = [
            {
                "sales_invoice": sales_invoice,
                "receipt_line": None,
                "amount": quantize_money(payment),
            }
        ]
        self.context["commission_financials"] = financials
        return attrs

    def _generate_voucher_number(self, tenant_id):
        count = SalesmanCommissionPayment.objects.filter(tenant_id=tenant_id).count() + 1
        return f"SCV-{count:05d}"

    def _resolve_payable_account(self):
        request = self.context["request"]
        current = getattr(request, "tenant_id", "") or request.user.tenant_id
        tenant_ids = [current] if current else []
        for code in get_user_active_dimension_codes(request.user):
            if code not in tenant_ids:
                tenant_ids.append(code)
        return resolve_default_payable_account(tenant_ids)

    def _replace_lines(self, payment, resolved_lines):
        payment.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
        for line in resolved_lines:
            SalesmanCommissionPaymentLine.objects.create(
                tenant_id=payment.tenant_id,
                payment=payment,
                sales_invoice=line.get("sales_invoice"),
                receipt_line=line.get("receipt_line"),
                amount=line["amount"],
            )

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        tenant_id = getattr(request, "tenant_id", None) or request.user.tenant_id
        salesman_id = validated_data.pop("salesman_id")
        sales_invoice_id = validated_data.pop("sales_invoice_id", None)
        payment_account_id = validated_data.pop("payment_account_id", None)
        validated_data.pop("lines", None)
        resolved_lines = self.context.get("resolved_lines") or []

        payment_total = quantize_money(validated_data.get("payment") or Decimal("0.00"))
        paid_amount = payment_total if payment_account_id else Decimal("0.00")
        payment = SalesmanCommissionPayment.objects.create(
            tenant_id=tenant_id,
            salesman_id=salesman_id,
            sales_invoice_id=sales_invoice_id
            or next(
                (
                    line["sales_invoice"].id
                    for line in resolved_lines
                    if line.get("sales_invoice")
                ),
                None,
            ),
            payable_account=self._resolve_payable_account(),
            payment_account_id=payment_account_id or None,
            paid_amount=paid_amount,
            voucher_number=self._generate_voucher_number(tenant_id),
            **validated_data,
        )
        self._replace_lines(payment, resolved_lines)
        return payment

    @transaction.atomic
    def update(self, instance, validated_data):
        instance.salesman_id = validated_data.pop("salesman_id", instance.salesman_id)
        if "sales_invoice_id" in validated_data:
            instance.sales_invoice_id = validated_data.pop("sales_invoice_id")
        if "payment_account_id" in validated_data:
            instance.payment_account_id = (
                validated_data.pop("payment_account_id") or None
            )
            # Manual edit with blank pay-from clears settlement; with account set, treat as full pay.
            if instance.payment_account_id:
                instance.paid_amount = quantize_money(
                    validated_data.get("payment", instance.payment) or Decimal("0.00")
                )
            else:
                instance.paid_amount = Decimal("0.00")
        if "paid_date" in validated_data:
            instance.paid_date = validated_data.pop("paid_date")
        elif not instance.payment_account_id:
            instance.paid_date = None
        validated_data.pop("lines", None)
        instance.payable_account = self._resolve_payable_account()
        instance.date = validated_data.get("date", instance.date)
        instance.payment = validated_data.get("payment", instance.payment)
        instance.remarks = validated_data.get("remarks", instance.remarks)
        instance.save()
        resolved_lines = self.context.get("resolved_lines")
        if resolved_lines is not None:
            self._replace_lines(instance, resolved_lines)
            if not instance.sales_invoice_id and resolved_lines:
                first_invoice = next(
                    (
                        line["sales_invoice"]
                        for line in resolved_lines
                        if line.get("sales_invoice")
                    ),
                    None,
                )
                if first_invoice:
                    instance.sales_invoice_id = first_invoice.id
                    instance.save(update_fields=["sales_invoice_id", "updated_at"])
        return instance
