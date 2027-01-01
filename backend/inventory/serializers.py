from rest_framework import serializers
from decimal import Decimal
import re
from django.db import transaction
from django.utils.timezone import now
from accounts.models import Account, Dimension
from accounts.dimensions import (
    ensure_account_in_dimension,
    get_user_active_dimension_codes,
)
from accounts.access_control import user_can_access_party
from common.tenancy import get_shared_tenant_ids, shared_master_exists
from inventory.party_accounts import (
    CUSTOMER_RECEIVABLE_CODE,
    SUPPLIER_PAYABLE_CODE,
    assign_default_party_account,
)
from accounts.journal import sync_party_opening_balance_journal
from .models import (
    Brand,
    Category,
    Customer,
    Supplier,
    OpeningStock,
    PartyOpeningBalance,
    Production,
    Product,
    ProductCostHistory,
    ProductCostState,
    ProductMaterial,
    ProductStock,
    RateList,
    RateListGroup,
    RateListLine,
    RawMaterial,
    Salesman,
    Size,
    Stock,
    Unit,
    Warehouse,
)
from .services import quantize_money

class NamedDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    tenant_id = serializers.CharField(required=False, allow_blank=True)


class CategoryDropdownOptionSerializer(NamedDropdownOptionSerializer):
    inventory_account = serializers.UUIDField(
        source="inventory_account_id",
        required=False,
        allow_null=True,
    )


class PartyDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    tenant_id = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField()
    business_name = serializers.CharField()
    account = serializers.UUIDField(source="account_id", allow_null=True)


class SalesmanDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    code = serializers.CharField()
    name = serializers.CharField()
    commission_on_sales = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
    )
    commission_on_recovery = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
    )


class WarehouseDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    tenant_id = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField()
    location = serializers.CharField(required=False, allow_blank=True)


class RawMaterialDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    tenant_id = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField()
    brand_name = serializers.SerializerMethodField()
    category_name = serializers.SerializerMethodField()
    purchase_unit = serializers.UUIDField(
        source="purchase_unit_id", required=False, allow_null=True
    )
    purchase_price = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    quantity = serializers.SerializerMethodField()

    def get_brand_name(self, obj):
        brand = getattr(obj, "brand", None)
        return getattr(brand, "name", "") or ""

    def get_category_name(self, obj):
        category = getattr(obj, "category", None)
        return getattr(category, "name", "") or ""

    def get_quantity(self, obj):
        value = getattr(obj, "quantity", None)
        if value is None:
            return "0.0000"
        return str(value)


class ProductDropdownOptionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    tenant_id = serializers.CharField(required=False, allow_blank=True)
    sku = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField()
    product_type = serializers.CharField()
    brand_id = serializers.UUIDField(allow_null=True, required=False)
    brand_name = serializers.SerializerMethodField()
    unit = serializers.UUIDField(source="unit_id", allow_null=True, required=False)
    unit_name = serializers.SerializerMethodField()
    confirmed_unit_cost = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    average_cost = serializers.SerializerMethodField()
    net_amount = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    quantity = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    moulding_charges = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    labour_charges = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    packaging_cost = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True
    )
    materials = serializers.SerializerMethodField()

    def get_brand_name(self, obj):
        brand = getattr(obj, "brand", None)
        return getattr(brand, "name", "") or ""

    def get_unit_name(self, obj):
        unit = getattr(obj, "unit", None)
        return getattr(unit, "name", "") or ""

    def get_average_cost(self, obj):
        value = getattr(obj, "_average_cost", None)
        if value is None:
            return "0.0000"
        return str(value)

    def get_materials(self, obj):
        materials = getattr(obj, "materials", None)
        if materials is None:
            return []
        rows = materials.all() if hasattr(materials, "all") else materials
        return ProductMaterialSerializer(rows, many=True).data


def validate_account_mapping(
    account,
    tenant_id,
    field_name,
    allowed_groups,
    allowed_types=None,
    require_postable=True,
):
    if account is None:
        return

    if account.deleted_at is not None:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' has been deleted "
                    f"and cannot be used."
                )
            }
        )

    if account.tenant_id != tenant_id:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' belongs to dimension "
                    f"'{account.tenant_id}', but this product is being saved in '{tenant_id}'. "
                    f"Choose an account from dimension '{tenant_id}', or create the same account "
                    f"code in that dimension."
                )
            }
        )

    if not account.is_active:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' is inactive."
                )
            }
        )

    has_children = account.children.filter(deleted_at__isnull=True).exists()
    if require_postable and not account.is_postable and has_children:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' must be a postable "
                    f"(leaf) account."
                )
            }
        )

    if allowed_groups and account.account_group not in allowed_groups:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code}' must belong to: "
                    f"{', '.join(allowed_groups)}."
                )
            }
        )

    if allowed_types and account.account_type not in allowed_types:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code}' must have account type: "
                    f"{', '.join(allowed_types)}."
                )
            }
        )


def validate_shared_account_mapping(
    account,
    tenant_ids,
    field_name,
    allowed_groups,
    allowed_types=None,
    require_postable=True,
):
    if account is None:
        return

    if account.deleted_at is not None:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' has been deleted "
                    f"and cannot be used."
                )
            }
        )

    if account.tenant_id not in tenant_ids:
        allowed = ", ".join(tenant_ids) if tenant_ids else "(none)"
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' belongs to dimension "
                    f"'{account.tenant_id}', which is outside your allowed dimensions "
                    f"({allowed})."
                )
            }
        )

    if not account.is_active:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' is inactive."
                )
            }
        )

    has_children = account.children.filter(deleted_at__isnull=True).exists()
    if require_postable and not account.is_postable and has_children:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code} — {account.name}' must be a postable "
                    f"(leaf) account."
                )
            }
        )

    if allowed_groups and account.account_group not in allowed_groups:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code}' must belong to: "
                    f"{', '.join(allowed_groups)}."
                )
            }
        )

    if allowed_types and account.account_type not in allowed_types:
        raise serializers.ValidationError(
            {
                field_name: (
                    f"Selected account '{account.code}' must have account type: "
                    f"{', '.join(allowed_types)}."
                )
            }
        )


def resolve_product_coa_defaults(category, attrs, instance=None):
    if not category:
        return attrs

    for field_name in ["inventory_account", "cogs_account", "revenue_account"]:
        incoming_value = attrs.get(field_name)
        current_value = getattr(instance, field_name, None) if instance else None
        category_value = get_category_account_for_tenant(
            category,
            field_name,
            attrs.get("tenant_id") or getattr(instance, "tenant_id", None),
        )

        if incoming_value is None and current_value is None and category_value is not None:
            attrs[field_name] = category_value

    return attrs


def get_category_account_for_tenant(category, field_name, tenant_id):
    account = getattr(category, field_name, None)
    if not account:
        return None
    return ensure_account_in_dimension(account, tenant_id)


def resolve_account_for_product_tenant(account, tenant_id, field_name):
    """
    Map a selected COA row onto the same account code in the product's
    dimension. Missing codes are cloned so one chart can be used in every
    dimension the user owns.
    """
    if account is None:
        return None
    if not tenant_id or account.tenant_id == tenant_id:
        return account

    cloned = ensure_account_in_dimension(account, tenant_id)
    if cloned and cloned.tenant_id == tenant_id:
        return cloned

    raise serializers.ValidationError(
        {
            field_name: (
                f"Account code '{account.code}' ({account.name}) could not be shared "
                f"into dimension '{tenant_id}'."
            )
        }
    )


def get_request_user_dimension_codes(request):
    tenant_ids = get_user_active_dimension_codes(request.user)
    tenant_id = getattr(request, "tenant_id", None) or request.user.tenant_id
    if tenant_id and tenant_id not in tenant_ids:
        tenant_ids.append(tenant_id)
    return tenant_ids


class InjectRequestTenantMixin:
    """Fill tenant_id from the request header when the client omits it on create."""

    def to_internal_value(self, data):
        tenant_id = data.get("tenant_id") if hasattr(data, "get") else None
        if not str(tenant_id or "").strip():
            request = self.context.get("request")
            resolved = resolve_record_tenant_id(
                request, getattr(self, "instance", None), None
            )
            if hasattr(data, "copy"):
                data = data.copy()
                data["tenant_id"] = resolved
            else:
                data = {**(data or {}), "tenant_id": resolved}
        return super().to_internal_value(data)


def resolve_record_tenant_id(request, instance=None, requested=None):
    allowed = get_request_user_dimension_codes(request)
    candidate = str(requested or "").strip()
    if not candidate:
        candidate = (
            getattr(instance, "tenant_id", None)
            or getattr(request, "tenant_id", None)
            or getattr(request.user, "tenant_id", "")
            or ""
        )
    candidate = str(candidate or "").strip()
    if not candidate:
        raise serializers.ValidationError({"tenant_id": "Select a dimension."})
    if allowed and candidate not in allowed:
        raise serializers.ValidationError(
            {
                "tenant_id": (
                    f"Dimension '{candidate}' is not available for this user."
                )
            }
        )
    return candidate


def reassign_raw_material_dimension(instance, old_tenant, new_tenant):
    if not old_tenant or not new_tenant or old_tenant == new_tenant:
        return
    Stock.objects.filter(
        raw_material=instance, tenant_id=old_tenant, deleted_at__isnull=True
    ).update(tenant_id=new_tenant)
    OpeningStock.objects.filter(
        raw_material=instance, tenant_id=old_tenant, deleted_at__isnull=True
    ).update(tenant_id=new_tenant)


def reassign_product_dimension(instance, old_tenant, new_tenant):
    if not old_tenant or not new_tenant or old_tenant == new_tenant:
        return
    ProductMaterial.objects.filter(product=instance).update(tenant_id=new_tenant)
    ProductStock.objects.filter(
        product=instance, tenant_id=old_tenant, deleted_at__isnull=True
    ).update(tenant_id=new_tenant)
    ProductCostState.objects.filter(
        product=instance, tenant_id=old_tenant, deleted_at__isnull=True
    ).update(tenant_id=new_tenant)
    ProductCostHistory.objects.filter(
        product=instance, tenant_id=old_tenant
    ).update(tenant_id=new_tenant)


class TenantUniqueNameSerializer(serializers.ModelSerializer):
    duplicate_name_message = "Record with this name already exists."

    def validate_name(self, value):
        tenant_id = self.context["request"].user.tenant_id
        qs = self.Meta.model.objects.filter(
            tenant_id=tenant_id,
            name=value,
            deleted_at__isnull=True,
        )

        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if qs.exists():
            raise serializers.ValidationError(self.duplicate_name_message)

        return value


class SharedUniqueNameSerializer(serializers.ModelSerializer):
    duplicate_name_message = "Record with this name already exists."

    def get_shared_tenant_ids(self):
        return get_request_user_dimension_codes(self.context["request"])

    def validate_name(self, value):
        qs = self.Meta.model.objects.filter(
            tenant_id__in=self.get_shared_tenant_ids(),
            name=value,
            deleted_at__isnull=True,
        )

        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)

        if qs.exists():
            raise serializers.ValidationError(self.duplicate_name_message)

        return value


class BrandSerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Brand with this name already exists."

    class Meta:
        model = Brand
        fields = "__all__"
        read_only_fields = ["tenant_id"]
        extra_kwargs = {"name": {"validators": []}}


class CategorySerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Category with this name already exists."

    class Meta:
        model = Category
        fields = "__all__"
        read_only_fields = ["tenant_id"]
        extra_kwargs = {"name": {"validators": []}}

    def validate(self, attrs):
        request = self.context["request"]
        tenant_id = (
            getattr(self.instance, "tenant_id", None)
            or getattr(request, "tenant_id", None)
            or request.user.tenant_id
        )
        account_fields = (
            ("inventory_account", [Account.AccountGroup.ASSET], [Account.AccountType.INVENTORY], False),
            ("cogs_account", [Account.AccountGroup.COGS], None, True),
            ("revenue_account", [Account.AccountGroup.REVENUE], None, True),
        )
        for field_name, groups, types, require_postable in account_fields:
            account = attrs.get(field_name)
            if account is None and self.instance is not None and field_name not in attrs:
                account = getattr(self.instance, field_name, None)
            if account is None:
                continue
            attrs[field_name] = resolve_account_for_product_tenant(account, tenant_id, field_name)
            validate_account_mapping(
                attrs[field_name],
                tenant_id,
                field_name,
                groups,
                types,
                require_postable=require_postable,
            )
        return attrs


class SizeSerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Size with this name already exists."

    class Meta:
        model = Size
        fields = "__all__"
        read_only_fields = ["tenant_id"]


class UnitSerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Unit with this name already exists."

    class Meta:
        model = Unit
        fields = "__all__"
        read_only_fields = ["tenant_id"]
        extra_kwargs = {"name": {"validators": []}}

    def validate_base_quantity(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Base quantity must be greater than 0.")
        return value

    def validate_breakdown_quantity(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Breakdown quantity must be greater than 0.")
        return value

    def validate(self, attrs):
        breakdown_unit = attrs.get(
            "breakdown_unit",
            getattr(self.instance, "breakdown_unit", ""),
        )
        if not str(breakdown_unit or "").strip():
            raise serializers.ValidationError(
                {"breakdown_unit": "Breakdown unit is required (for example: Gram, ML, PCS)."}
            )
        return attrs


class ProductMaterialSerializer(serializers.ModelSerializer):
    raw_material_id = serializers.PrimaryKeyRelatedField(
        source="raw_material",
        queryset=RawMaterial.objects.all(),
        allow_null=True,
        required=False,
    )
    component_product_id = serializers.PrimaryKeyRelatedField(
        source="component_product",
        queryset=Product.objects.all(),
        allow_null=True,
        required=False,
    )
    uom_id = serializers.PrimaryKeyRelatedField(
        source="uom", queryset=Unit.objects.all(), allow_null=True, required=False
    )
    raw_material_name = serializers.ReadOnlyField(source="raw_material.name")
    component_product_name = serializers.ReadOnlyField(source="component_product.name")
    uom_name = serializers.ReadOnlyField(source="uom.name")

    class Meta:
        model = ProductMaterial
        fields = [
            "id",
            "component_type",
            "raw_material_id",
            "raw_material_name",
            "component_product_id",
            "component_product_name",
            "uom_id",
            "uom_name",
            "quantity",
            "rate",
            "amount",
        ]
        read_only_fields = ["id", "amount"]

    def validate(self, data):
        quantity = data.get("quantity", 0)
        rate = data.get("rate", 0)
        component_type = data.get("component_type", "RAW_MATERIAL")
        raw_material = data.get("raw_material")
        component_product = data.get("component_product")

        if quantity <= 0:
            raise serializers.ValidationError("Quantity must be greater than 0")

        if rate < 0:
            raise serializers.ValidationError("Rate cannot be negative")

        if component_type == "RAW_MATERIAL":
            if raw_material is None:
                raise serializers.ValidationError({"raw_material_id": "Raw material is required."})
            if component_product is not None:
                raise serializers.ValidationError({"component_product_id": "Do not select finished good for raw material line."})
        elif component_type == "FINISHED_GOOD":
            if component_product is None:
                raise serializers.ValidationError({"component_product_id": "Finished good is required."})
            if raw_material is not None:
                raise serializers.ValidationError({"raw_material_id": "Do not select raw material for finished good line."})
        elif component_type == "ASSEMBLY_PRODUCT":
            if component_product is None:
                raise serializers.ValidationError({"component_product_id": "Assembly product is required."})
            if raw_material is not None:
                raise serializers.ValidationError({"raw_material_id": "Do not select raw material for assembly product line."})
        else:
            raise serializers.ValidationError({"component_type": "Invalid component type."})

        data["amount"] = quantize_money(Decimal(str(quantity or 0)) * Decimal(str(rate or 0)))
        return data


class ProductSerializer(InjectRequestTenantMixin, serializers.ModelSerializer):
    quantity = serializers.DecimalField(max_digits=14, decimal_places=4, read_only=True)
    materials = ProductMaterialSerializer(many=True, required=False)
    tenant_name = serializers.SerializerMethodField()
    average_cost = serializers.SerializerMethodField()
    stock_value = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "tenant_id",
            "tenant_name",
            "sku",
            "name",
            "product_type",
            "direct_price",
            "moulding_charges",
            "labour_charges",
            "packaging_cost",
            "use_calculated_cost",
            "confirmed_unit_cost",
            "net_amount",
            "brand",
            "category",
            "unit",
            "inventory_account",
            "cogs_account",
            "revenue_account",
            "quantity",
            "average_cost",
            "stock_value",
            "materials",
        ]
        read_only_fields = ["tenant_name"]
        extra_kwargs = {"tenant_id": {"required": False, "allow_blank": False}}
        validators = []

    def get_tenant_name(self, obj):
        if not hasattr(self, "_dimension_name_cache"):
            self._dimension_name_cache = {}

        tenant_id = obj.tenant_id
        if tenant_id not in self._dimension_name_cache:
            dimension = Dimension.objects.filter(code=tenant_id).only("name").first()
            self._dimension_name_cache[tenant_id] = dimension.name if dimension else ""
        return self._dimension_name_cache[tenant_id]

    def _get_cost_state(self, obj):
        if not hasattr(self, "_cost_state_cache"):
            self._cost_state_cache = {}

        cache_key = str(obj.id)
        if cache_key not in self._cost_state_cache:
            self._cost_state_cache[cache_key] = ProductCostState.objects.filter(
                tenant_id=obj.tenant_id,
                product_id=obj.id,
                deleted_at__isnull=True,
            ).first()
        return self._cost_state_cache[cache_key]

    def get_average_cost(self, obj):
        state = self._get_cost_state(obj)
        return state.average_cost if state else Decimal("0.0000")

    def get_stock_value(self, obj):
        state = self._get_cost_state(obj)
        return state.total_value if state else Decimal("0.00")

    def _get_dimension_sku_code(self, tenant_id):
        dimension = Dimension.objects.filter(code=tenant_id).first()
        return str(getattr(dimension, "sku_code", "") or tenant_id or "SKU").strip().upper()

    def _generate_next_sku(self, tenant_id):
        sku_code = self._get_dimension_sku_code(tenant_id)
        sku_prefix = f"{sku_code} - "
        sku_numbers = []
        for sku in Product.objects.filter(
            tenant_id=tenant_id,
            deleted_at__isnull=True,
            sku__istartswith=sku_prefix,
        ).values_list("sku", flat=True):
            match = re.fullmatch(rf"{re.escape(sku_prefix)}(\d+)", sku or "", re.IGNORECASE)
            if match:
                sku_numbers.append(int(match.group(1)))

        next_number = (max(sku_numbers) + 1) if sku_numbers else 1
        while True:
            sku = f"{sku_prefix}{next_number:04d}"
            exists = Product.objects.filter(
                tenant_id=tenant_id,
                deleted_at__isnull=True,
                sku=sku,
            ).exists()
            if not exists:
                return sku
            next_number += 1

    def _validate_sku(self, sku, tenant_id):
        normalized_sku = str(sku or "").strip().upper()
        if not normalized_sku:
            return ""

        if not (
            re.fullmatch(r"[A-Z0-9_-]+ - \d{4,}", normalized_sku)
            or re.fullmatch(r"SKU-\d{4,}", normalized_sku)
        ):
            raise serializers.ValidationError(
                {
                    "sku": (
                        f"SKU '{normalized_sku}' is invalid. Use the format like "
                        f"'{self._get_dimension_sku_code(tenant_id)} - 0001'."
                    )
                }
            )

        existing = Product.objects.filter(
            tenant_id=tenant_id,
            deleted_at__isnull=True,
            sku=normalized_sku,
        )
        if self.instance:
            existing = existing.exclude(id=self.instance.id)
        if existing.exists():
            raise serializers.ValidationError(
                {
                    "sku": (
                        f"SKU '{normalized_sku}' already exists in dimension '{tenant_id}'."
                    )
                }
            )

        return normalized_sku

    def validate_name(self, value):
        name = str(value or "").strip()
        if not name:
            raise serializers.ValidationError("Name is required.")

        request = self.context["request"]
        requested_tenant = None
        if hasattr(self, "initial_data"):
            requested_tenant = self.initial_data.get("tenant_id")
        tenant_id = resolve_record_tenant_id(
            request, self.instance, requested_tenant
        )
        existing = Product.objects.filter(
            tenant_id=tenant_id,
            name=name,
            deleted_at__isnull=True,
        )
        if self.instance:
            existing = existing.exclude(id=self.instance.id)
        if existing.exists():
            raise serializers.ValidationError(
                f"A product named '{name}' already exists in dimension '{tenant_id}'."
            )
        return name

    def validate(self, data):
        request = self.context["request"]
        tenant_id = resolve_record_tenant_id(
            request, self.instance, data.get("tenant_id")
        )
        shared_tenant_ids = get_request_user_dimension_codes(request)
        product_type = data.get("product_type")
        materials = data.get("materials", [])
        brand = data.get("brand", getattr(self.instance, "brand", None))
        category = data.get("category", getattr(self.instance, "category", None))
        unit = data.get("unit", getattr(self.instance, "unit", None))
        data["sku"] = self._validate_sku(
            data.get("sku", getattr(self.instance, "sku", "")),
            tenant_id,
        )

        normalized_product_type = (
            "ASSEMBLY_PRODUCT" if product_type in {"MANUFACTURED"} else
            "FINISHED_GOOD" if product_type in {"READY_MADE"} else product_type
        )

        if normalized_product_type == "RAW_MATERIAL":
            raise serializers.ValidationError(
                "Raw materials should be created from the raw material module."
            )

        if normalized_product_type == "FINISHED_GOOD" and materials:
            raise serializers.ValidationError(
                "Finished goods cannot have component line items"
            )
        if normalized_product_type == "ASSEMBLY_PRODUCT" and not materials:
            raise serializers.ValidationError(
                "Assembly products must include at least one component line item"
            )

        if normalized_product_type == "FINISHED_GOOD" and data.get("direct_price", 0) < 0:
            raise serializers.ValidationError(
                {"direct_price": "Direct finished goods per-unit price cannot be negative."}
            )

        use_calculated_cost = data.get(
            "use_calculated_cost",
            getattr(self.instance, "use_calculated_cost", True),
        )
        confirmed_unit_cost = data.get(
            "confirmed_unit_cost",
            getattr(self.instance, "confirmed_unit_cost", 0),
        )
        if normalized_product_type == "ASSEMBLY_PRODUCT" and not use_calculated_cost:
            if confirmed_unit_cost is None or Decimal(str(confirmed_unit_cost)) <= 0:
                raise serializers.ValidationError(
                    {"confirmed_unit_cost": "Provide confirmed unit cost when calculated cost is disabled."}
                )
        component_keys = []
        for index, material in enumerate(materials, start=1):
            uom = material.get("uom")
            if uom and (uom.tenant_id not in shared_tenant_ids or uom.deleted_at is not None):
                raise serializers.ValidationError(
                    {
                        "materials": (
                            f"Line {index}: unit '{getattr(uom, 'name', uom)}' belongs to "
                            f"dimension '{getattr(uom, 'tenant_id', '?')}' and is not available "
                            f"for product dimension '{tenant_id}'."
                        )
                    }
                )

            if material["component_type"] == "RAW_MATERIAL":
                raw_material = material["raw_material"]
                if raw_material.tenant_id != tenant_id:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: raw material '{raw_material.name}' belongs to "
                                f"dimension '{raw_material.tenant_id}', but this product is being "
                                f"saved in '{tenant_id}'. Components must match the product dimension."
                            )
                        }
                    )
                component_keys.append(f"RAW_MATERIAL:{raw_material.id}")
            elif material["component_type"] == "FINISHED_GOOD":
                component_product = material["component_product"]
                if component_product.tenant_id != tenant_id:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: finished good '{component_product.name}' belongs to "
                                f"dimension '{component_product.tenant_id}', but this product is being "
                                f"saved in '{tenant_id}'. Components must match the product dimension."
                            )
                        }
                    )
                if component_product.product_type not in {"FINISHED_GOOD", "READY_MADE"}:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: '{component_product.name}' is not a finished good "
                                f"and cannot be used as a finished-good component."
                            )
                        }
                    )
                if self.instance and component_product.id == self.instance.id:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: assembly product cannot use itself as a component."
                            )
                        }
                    )
                component_keys.append(f"FINISHED_GOOD:{component_product.id}")
            elif material["component_type"] == "ASSEMBLY_PRODUCT":
                component_product = material["component_product"]
                if component_product.tenant_id != tenant_id:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: assembly product '{component_product.name}' belongs to "
                                f"dimension '{component_product.tenant_id}', but this product is being "
                                f"saved in '{tenant_id}'. Components must match the product dimension."
                            )
                        }
                    )
                if component_product.product_type not in {"ASSEMBLY_PRODUCT", "MANUFACTURED"}:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: '{component_product.name}' is not an assembly product "
                                f"and cannot be used as an assembly component."
                            )
                        }
                    )
                if self.instance and component_product.id == self.instance.id:
                    raise serializers.ValidationError(
                        {
                            "materials": (
                                f"Line {index}: assembly product cannot use itself as a component."
                            )
                        }
                    )
                component_keys.append(f"ASSEMBLY_PRODUCT:{component_product.id}")

        if len(set(component_keys)) != len(component_keys):
            raise serializers.ValidationError(
                {"materials": "Duplicate assembly components are not allowed."}
            )

        if brand and (
            brand.tenant_id not in shared_tenant_ids or brand.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {
                    "brand": (
                        f"Selected brand '{brand.name}' belongs to dimension '{brand.tenant_id}', "
                        f"which is not available while saving in '{tenant_id}'."
                    )
                }
            )

        if category and (
            category.tenant_id not in shared_tenant_ids or category.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {
                    "category": (
                        f"Selected category '{category.name}' belongs to dimension "
                        f"'{category.tenant_id}', which is not available while saving in '{tenant_id}'."
                    )
                }
            )

        if unit and (
            unit.tenant_id not in shared_tenant_ids or unit.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {
                    "unit": (
                        f"Selected unit '{unit.name}' belongs to dimension '{unit.tenant_id}', "
                        f"which is not available while saving in '{tenant_id}'."
                    )
                }
            )

        data["tenant_id"] = tenant_id
        if (
            self.instance
            and self.instance.tenant_id != tenant_id
            and data.get("sku", getattr(self.instance, "sku", ""))
        ):
            sku = data.get("sku") or self.instance.sku
            sku_taken = (
                Product.objects.filter(
                    tenant_id=tenant_id,
                    sku=sku,
                    deleted_at__isnull=True,
                )
                .exclude(pk=self.instance.pk)
                .exists()
            )
            if sku_taken:
                data["sku"] = self._generate_next_sku(tenant_id)

        data = resolve_product_coa_defaults(category, data, instance=self.instance)

        data["inventory_account"] = resolve_account_for_product_tenant(
            data.get("inventory_account"),
            tenant_id,
            "inventory_account",
        )
        data["cogs_account"] = resolve_account_for_product_tenant(
            data.get("cogs_account"),
            tenant_id,
            "cogs_account",
        )
        data["revenue_account"] = resolve_account_for_product_tenant(
            data.get("revenue_account"),
            tenant_id,
            "revenue_account",
        )
        validate_account_mapping(
            data.get("inventory_account"),
            tenant_id,
            "inventory_account",
            [Account.AccountGroup.ASSET],
            [Account.AccountType.INVENTORY],
            require_postable=False,
        )
        validate_account_mapping(
            data.get("cogs_account"),
            tenant_id,
            "cogs_account",
            [Account.AccountGroup.COGS],
        )
        validate_account_mapping(
            data.get("revenue_account"),
            tenant_id,
            "revenue_account",
            [Account.AccountGroup.REVENUE],
        )

        data["product_type"] = normalized_product_type
        data["tenant_id"] = tenant_id
        return data

    def create(self, validated_data):
        materials_data = validated_data.pop("materials", [])
        request = self.context["request"]
        tenant_id = str(
            validated_data.pop("tenant_id", None)
            or getattr(request, "tenant_id", None)
            or getattr(request.user, "tenant_id", "")
            or ""
        ).strip()
        if not tenant_id:
            raise serializers.ValidationError(
                {"tenant_id": "Select a dimension."}
            )
        if not validated_data.get("sku"):
            validated_data["sku"] = self._generate_next_sku(tenant_id)

        product = Product.objects.create(tenant_id=tenant_id, **validated_data)

        component_total = Decimal("0.00")

        for material in materials_data:
            material_obj = ProductMaterial.objects.create(
                tenant_id=tenant_id,
                product=product,  # ✅ FIX
                component_type=material["component_type"],
                raw_material=material.get("raw_material"),
                component_product=material.get("component_product"),
                uom=material.get("uom"),
                quantity=material["quantity"],
                rate=material["rate"],
                amount=material["amount"],
            )
            component_total += Decimal(str(material_obj.amount or 0))

        if product.product_type == "ASSEMBLY_PRODUCT":
            calculated = (
                component_total
                + Decimal(str(product.packaging_cost or 0))
                + Decimal(str(product.moulding_charges or 0))
                + Decimal(str(product.labour_charges or 0))
            )
            final_cost = calculated if product.use_calculated_cost else Decimal(
                str(product.confirmed_unit_cost or 0)
            )
            product.confirmed_unit_cost = final_cost
            product.net_amount = quantize_money(final_cost)
        elif product.product_type == "FINISHED_GOOD":
            product.confirmed_unit_cost = Decimal(str(product.direct_price or 0))
            product.net_amount = quantize_money(product.direct_price or 0)
        else:
            product.net_amount = quantize_money(component_total)
        product.save()

        return product

    @transaction.atomic
    def update(self, instance, validated_data):
        materials_data = validated_data.pop("materials", [])
        old_tenant = instance.tenant_id
        tenant_id = str(
            validated_data.pop("tenant_id", instance.tenant_id) or ""
        ).strip()
        if not tenant_id:
            raise serializers.ValidationError(
                {"tenant_id": "Select a dimension."}
            )
        instance.tenant_id = tenant_id

        ProductMaterial.objects.filter(
            product=instance, deleted_at__isnull=True
        ).update(deleted_at=now())

        instance.name = validated_data.get("name", instance.name)
        next_sku = validated_data.get("sku", instance.sku)
        instance.sku = next_sku or self._generate_next_sku(tenant_id)
        instance.product_type = validated_data.get(
            "product_type", instance.product_type
        )
        instance.direct_price = validated_data.get("direct_price", instance.direct_price)
        instance.brand = validated_data.get("brand", instance.brand)
        instance.moulding_charges = validated_data.get(
            "moulding_charges", instance.moulding_charges
        )
        instance.labour_charges = validated_data.get(
            "labour_charges", instance.labour_charges
        )
        instance.packaging_cost = validated_data.get(
            "packaging_cost", instance.packaging_cost
        )
        instance.use_calculated_cost = validated_data.get(
            "use_calculated_cost", instance.use_calculated_cost
        )
        instance.confirmed_unit_cost = validated_data.get(
            "confirmed_unit_cost", instance.confirmed_unit_cost
        )
        instance.category = validated_data.get("category", instance.category)
        instance.unit = validated_data.get("unit", instance.unit)
        instance.inventory_account = validated_data.get(
            "inventory_account", instance.inventory_account
        )
        instance.cogs_account = validated_data.get("cogs_account", instance.cogs_account)
        instance.revenue_account = validated_data.get(
            "revenue_account", instance.revenue_account
        )
        component_total = Decimal("0.00")
        instance.save()
        if old_tenant != tenant_id:
            reassign_product_dimension(instance, old_tenant, tenant_id)

        for material in materials_data:
            material_obj = ProductMaterial.objects.create(
                tenant_id=tenant_id,
                product=instance,
                component_type=material.get("component_type", "RAW_MATERIAL"),
                raw_material=material.get("raw_material"),
                component_product=material.get("component_product"),
                uom=material.get("uom"),
                quantity=material.get("quantity"),
                rate=material.get("rate"),
                amount=material.get("amount"),
            )
            component_total += Decimal(str(material_obj.amount or 0))

        if instance.product_type == "ASSEMBLY_PRODUCT":
            calculated = (
                component_total
                + Decimal(str(instance.packaging_cost or 0))
                + Decimal(str(instance.moulding_charges or 0))
                + Decimal(str(instance.labour_charges or 0))
            )
            final_cost = calculated if instance.use_calculated_cost else Decimal(
                str(instance.confirmed_unit_cost or 0)
            )
            instance.confirmed_unit_cost = final_cost
            instance.net_amount = quantize_money(final_cost)
        elif instance.product_type == "FINISHED_GOOD":
            instance.confirmed_unit_cost = Decimal(str(instance.direct_price or 0))
            instance.net_amount = quantize_money(instance.direct_price or 0)
        else:
            instance.net_amount = quantize_money(component_total)
        instance.save()
        return instance


class PartySerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer  # we'll dynamically switch in view
        fields = [
            "id",
            "tenant_id",
            "name",
            "business_name",
            "email",
            "phone_number",
            "address",
            "account",
        ]
        read_only_fields = ["tenant_id"]

    def get_model(self):
        return self.context.get("party_model", self.Meta.model)

    def validate_business_name(self, value):
        request = self.context["request"]
        tenant_ids = get_request_user_dimension_codes(request)
        instance = getattr(self, "instance", None)
        model = self.get_model()

        qs = model.objects.filter(
            tenant_id__in=tenant_ids, business_name=value, deleted_at__isnull=True
        )
        if instance:
            qs = qs.exclude(pk=instance.pk)

        if qs.exists():
            raise serializers.ValidationError(
                f"{model.__name__} with this business name already exists"
            )
        return value

    def validate(self, attrs):
        tenant_id = getattr(self.context["request"], "tenant_id", None) or self.context[
            "request"
        ].user.tenant_id
        model = self.get_model()
        attrs = assign_default_party_account(model, attrs, self.context["request"])
        allowed_type = (
            Account.AccountType.RECEIVABLE
            if model is Customer
            else Account.AccountType.PAYABLE
        )
        account = attrs.get("account")
        # A/c Payables (2130) is a parent in this chart, and existing suppliers
        # plus journals already post to it. Keep that control account usable.
        control_code = (
            CUSTOMER_RECEIVABLE_CODE if model is Customer else SUPPLIER_PAYABLE_CODE
        )
        validate_account_mapping(
            account,
            tenant_id,
            "account",
            [Account.AccountGroup.ASSET if model is Customer else Account.AccountGroup.LIABILITY],
            allowed_types=[allowed_type],
            require_postable=not (account and account.code == control_code),
        )
        return attrs


class SalesmanSerializer(serializers.ModelSerializer):
    class Meta:
        model = Salesman
        fields = [
            "id",
            "code",
            "name",
            "email",
            "phone_number",
            "commission_on_sales",
            "commission_on_recovery",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "code", "created_at", "updated_at"]

    def _generate_salesman_code(self, tenant_ids):
        prefix = "SM-"
        numbers = []
        for code in Salesman.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            code__startswith=prefix,
        ).values_list("code", flat=True):
            match = re.fullmatch(r"SM-(\d+)", code or "")
            if match:
                numbers.append(int(match.group(1)))

        next_number = (max(numbers) + 1) if numbers else 1
        while True:
            candidate = f"{prefix}{next_number:05d}"
            if not Salesman.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
                code=candidate,
            ).exists():
                return candidate
            next_number += 1

    def _validate_commission(self, value):
        if value is None:
            return Decimal("0.00")
        if value < 0 or value > 100:
            raise serializers.ValidationError(
                "Commission must be between 0 and 100 percent."
            )
        return value

    def validate_commission_on_sales(self, value):
        return self._validate_commission(value)

    def validate_commission_on_recovery(self, value):
        return self._validate_commission(value)

    def validate_email(self, value):
        if value == "":
            return None
        return value

    def create(self, validated_data):
        request = self.context["request"]
        tenant_id = getattr(request, "tenant_id", None) or request.user.tenant_id
        tenant_ids = get_request_user_dimension_codes(request)
        validated_data["tenant_id"] = tenant_id
        validated_data["code"] = self._generate_salesman_code(tenant_ids)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("code", None)
        return super().update(instance, validated_data)


class WarehouseSerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Warehouse with this name already exists."

    class Meta:
        model = Warehouse
        fields = ["id", "name", "location"]
        read_only_fields = ["tenant_id"]
        extra_kwargs = {"name": {"validators": []}}


class OpeningStockDetailedSerializer(serializers.Serializer):
    """Detailed warehouse and raw material data for enrich response"""

    id = serializers.UUIDField()
    name = serializers.CharField()


class RawMaterialSerializer(InjectRequestTenantMixin, serializers.ModelSerializer):
    class Meta:
        model = RawMaterial
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at", "deleted_at"]
        extra_kwargs = {
            "selling_unit": {"required": False},
            "selling_price": {"required": False},
            "tenant_id": {"required": False, "allow_blank": False},
            "name": {"validators": []},
        }
        validators = []

    def validate_name(self, value):
        name = str(value or "").strip()
        if not name:
            raise serializers.ValidationError("Name is required.")

        request = self.context["request"]
        requested_tenant = None
        if hasattr(self, "initial_data"):
            requested_tenant = self.initial_data.get("tenant_id")
        tenant_id = resolve_record_tenant_id(
            request, self.instance, requested_tenant
        )
        existing = RawMaterial.objects.filter(
            tenant_id=tenant_id,
            name=name,
            deleted_at__isnull=True,
        )
        if self.instance:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise serializers.ValidationError(
                f"A raw material named '{name}' already exists in dimension '{tenant_id}'."
            )
        return name

    def validate(self, attrs):
        request = self.context["request"]
        tenant_id = resolve_record_tenant_id(
            request, self.instance, attrs.get("tenant_id")
        )
        attrs["tenant_id"] = tenant_id
        shared_tenant_ids = get_request_user_dimension_codes(request)
        if "purchase_price" in attrs:
            attrs["purchase_price"] = attrs.get("purchase_price") or 0

        brand = attrs.get("brand") or getattr(self.instance, "brand", None)
        if brand and (
            brand.tenant_id not in shared_tenant_ids or brand.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {"brand": "Selected brand is not available for this tenant."}
            )

        category = attrs.get("category") or getattr(self.instance, "category", None)
        if category and (
            category.tenant_id not in shared_tenant_ids
            or category.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {"category": "Selected category is not available for this tenant."}
            )
        if category and getattr(category, "inventory_account", None):
            attrs["inventory_account"] = get_category_account_for_tenant(
                category,
                "inventory_account",
                tenant_id,
            )

        purchase_unit = attrs.get("purchase_unit") or getattr(self.instance, "purchase_unit", None)
        if purchase_unit and (
            purchase_unit.tenant_id not in shared_tenant_ids
            or purchase_unit.deleted_at is not None
        ):
            raise serializers.ValidationError(
                {"purchase_unit": "Selected unit is not available for this tenant."}
            )

        if purchase_unit:
            attrs["selling_unit"] = purchase_unit
        attrs["selling_price"] = 0
        if attrs.get("inventory_account"):
            attrs["inventory_account"] = resolve_account_for_product_tenant(
                attrs.get("inventory_account"),
                tenant_id,
                "inventory_account",
            )
        validate_account_mapping(
            attrs.get("inventory_account"),
            tenant_id,
            "inventory_account",
            [Account.AccountGroup.ASSET],
            [Account.AccountType.INVENTORY],
            require_postable=False,
        )
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        old_tenant = instance.tenant_id
        new_tenant = validated_data.get("tenant_id", old_tenant)
        instance = super().update(instance, validated_data)
        if old_tenant != new_tenant:
            reassign_raw_material_dimension(instance, old_tenant, new_tenant)
        return instance


class RawMaterialDetailedSerializer(serializers.ModelSerializer):
    quantity = serializers.DecimalField(max_digits=14, decimal_places=4, read_only=True)
    unit_name = serializers.ReadOnlyField()
    brand_name = serializers.ReadOnlyField()
    category_name = serializers.ReadOnlyField()
    brand = serializers.SerializerMethodField()
    category = serializers.SerializerMethodField()
    purchase_unit = serializers.SerializerMethodField()

    class Meta:
        model = RawMaterial
        fields = [
            "id",
            "tenant_id",
            "name",
            "brand",
            "brand_name",
            "category_name",
            "unit_name",
            "category",
            "purchase_unit",
            "inventory_account",
            "quantity",
            "purchase_price",
        ]

    def get_brand(self, obj):
        return {"id": str(obj.brand.id), "name": obj.brand.name}

    def get_category(self, obj):
        return {"id": str(obj.category.id), "name": obj.category.name}

    def get_purchase_unit(self, obj):
        return {"id": str(obj.purchase_unit.id), "name": obj.purchase_unit.name}

class OpeningStockSerializer(serializers.ModelSerializer):
    warehouse = OpeningStockDetailedSerializer(read_only=True)
    warehouse_id = serializers.UUIDField(write_only=True)
    raw_material = RawMaterialDetailedSerializer(read_only=True)
    raw_material_id = serializers.UUIDField(write_only=True)
    quantity = serializers.DecimalField(max_digits=14, decimal_places=4)
    previous_availability = serializers.SerializerMethodField()
    current_availability = serializers.SerializerMethodField()
    available_quantity = serializers.SerializerMethodField()

    class Meta:
        model = OpeningStock
        fields = [
            "id",
            "date",
            "warehouse",
            "warehouse_id",
            "raw_material",
            "raw_material_id",
            "quantity",
            "previous_availability",
            "current_availability",
            "available_quantity",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "previous_availability",
            "current_availability",
            "available_quantity",
        ]

    def get_previous_availability(self, obj):
        current = self.context.get("total_quantities", {}).get(
            str(obj.raw_material_id), 0
        )
        quantity = float(obj.quantity or 0)
        return max(0, current - quantity)

    def get_current_availability(self, obj):
        return float(
            self.context.get("total_quantities", {}).get(str(obj.raw_material_id), 0)
        )

    def get_available_quantity(self, obj):
        return float(
            self.context.get("total_quantities", {}).get(str(obj.raw_material_id), 0)
        )

    def validate_date(self, value):
        if not value:
            raise serializers.ValidationError("Date is required")
        return value

    def validate_warehouse_id(self, value):
        if not shared_master_exists(Warehouse, self.context["request"], value):
            raise serializers.ValidationError("Warehouse not found")
        return value

    def validate_raw_material_id(self, value):
        tenant_id = self.context["request"].user.tenant_id
        if not RawMaterial.objects.filter(
            id=value, tenant_id=tenant_id, deleted_at__isnull=True
        ).exists():
            raise serializers.ValidationError("Raw material not found for this tenant")
        return value

    def validate_quantity(self, value):
        if value < 0:
            raise serializers.ValidationError("Quantity must be at least 0")
        return value

    def validate(self, data):
        tenant_id = self.context["request"].user.tenant_id
        warehouse_id = data.get("warehouse_id") or (
            self.instance.warehouse_id if self.instance else None
        )
        raw_material_id = data.get("raw_material_id") or (
            self.instance.raw_material_id if self.instance else None
        )
        date = data.get("date") or (self.instance.date if self.instance else None)
        exclude_id = self.instance.id if self.instance else None

        if warehouse_id and raw_material_id and date:
            duplicate = OpeningStock.objects.filter(
                tenant_id=tenant_id,
                date=date,
                warehouse_id=warehouse_id,
                raw_material_id=raw_material_id,
                deleted_at__isnull=True,
            )
            if exclude_id:
                duplicate = duplicate.exclude(id=exclude_id)

            if duplicate.exists():
                raise serializers.ValidationError(
                    "Opening stock already exists for this date, warehouse, and raw material"
                )

        return data

    def create(self, validated_data):
        tenant_id = self.context["request"].user.tenant_id
        warehouse_id = validated_data.pop("warehouse_id")
        raw_material_id = validated_data.pop("raw_material_id")
        quantity = validated_data.pop("quantity")

        opening_stock = OpeningStock.objects.create(
            tenant_id=tenant_id,
            warehouse_id=warehouse_id,
            raw_material_id=raw_material_id,
            quantity=quantity,
            **validated_data,
        )
        return opening_stock

    def update(self, instance, validated_data):
        warehouse_id = validated_data.pop("warehouse_id", None)
        raw_material_id = validated_data.pop("raw_material_id", None)
        quantity = validated_data.pop("quantity", None)

        if warehouse_id:
            instance.warehouse_id = warehouse_id
        if raw_material_id:
            instance.raw_material_id = raw_material_id
        if quantity is not None:
            instance.quantity = quantity

        instance.save()
        return instance


class ProductDetailedSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    unit = serializers.SerializerMethodField()

    def get_unit(self, obj):
        if getattr(obj, "unit", None) is None:
            return None
        return obj.unit.name


class ProductionSerializer(serializers.ModelSerializer):
    warehouse = OpeningStockDetailedSerializer(read_only=True)
    warehouse_id = serializers.UUIDField(write_only=True)
    product = ProductDetailedSerializer(read_only=True)
    product_id = serializers.UUIDField(write_only=True)
    previous_availability = serializers.SerializerMethodField()
    current_availability = serializers.SerializerMethodField()
    available_quantity = serializers.SerializerMethodField()

    class Meta:
        model = Production
        fields = [
            "id",
            "date",
            "warehouse",
            "warehouse_id",
            "product",
            "product_id",
            "quantity",
            "previous_availability",
            "current_availability",
            "available_quantity",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "previous_availability",
            "current_availability",
            "available_quantity",
        ]

    def get_previous_availability(self, obj):
        key = f"{obj.warehouse_id}:{obj.product_id}"
        current = self.context.get("total_quantities", {}).get(key, 0)
        quantity = float(obj.quantity or 0)
        return current - quantity

    def get_current_availability(self, obj):
        key = f"{obj.warehouse_id}:{obj.product_id}"
        return float(self.context.get("total_quantities", {}).get(key, 0))

    def get_available_quantity(self, obj):
        key = f"{obj.warehouse_id}:{obj.product_id}"
        return float(self.context.get("total_quantities", {}).get(key, 0))

    def validate_date(self, value):
        if not value:
            raise serializers.ValidationError("Date is required")
        return value

    def validate_warehouse_id(self, value):
        if not shared_master_exists(Warehouse, self.context["request"], value):
            raise serializers.ValidationError("Warehouse not found")
        return value

    def validate_product_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        product = Product.objects.filter(
            id=value, tenant_id__in=tenant_ids, deleted_at__isnull=True
        ).first()
        if not product:
            raise serializers.ValidationError("Product not found for this tenant")
        if product.product_type not in {"ASSEMBLY_PRODUCT", "MANUFACTURED"}:
            raise serializers.ValidationError(
                "Only assembly products can be used in production entries."
            )
        return value

    def validate_quantity(self, value):
        if value == 0:
            raise serializers.ValidationError("Quantity cannot be 0")
        return value

    def _product_for_id(self, product_id):
        if not product_id:
            return None
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        return Product.objects.filter(
            id=product_id, tenant_id__in=tenant_ids, deleted_at__isnull=True
        ).first()

    def validate(self, data):
        warehouse_id = data.get("warehouse_id") or (
            self.instance.warehouse_id if self.instance else None
        )
        product_id = data.get("product_id") or (
            self.instance.product_id if self.instance else None
        )
        date = data.get("date") or (self.instance.date if self.instance else None)
        exclude_id = self.instance.id if self.instance else None
        product = self._product_for_id(product_id)
        tenant_id = (
            product.tenant_id
            if product
            else (self.instance.tenant_id if self.instance else None)
        )

        if warehouse_id and product_id and date and tenant_id:
            duplicate = Production.objects.filter(
                tenant_id=tenant_id,
                date=date,
                warehouse_id=warehouse_id,
                product_id=product_id,
                deleted_at__isnull=True,
            )
            if exclude_id:
                duplicate = duplicate.exclude(id=exclude_id)

            if duplicate.exists():
                raise serializers.ValidationError(
                    "Production already exists for this date, warehouse, and product"
                )

        return data

    def create(self, validated_data):
        warehouse_id = validated_data.pop("warehouse_id")
        product_id = validated_data.pop("product_id")
        quantity = validated_data.pop("quantity")
        product = self._product_for_id(product_id)
        tenant_id = product.tenant_id if product else self.context["request"].user.tenant_id

        return Production.objects.create(
            tenant_id=tenant_id,
            warehouse_id=warehouse_id,
            product_id=product_id,
            quantity=quantity,
            **validated_data,
        )

    def update(self, instance, validated_data):
        warehouse_id = validated_data.pop("warehouse_id", None)
        product_id = validated_data.pop("product_id", None)
        quantity = validated_data.pop("quantity", None)

        if warehouse_id:
            instance.warehouse_id = warehouse_id
        if product_id:
            instance.product_id = product_id
            product = self._product_for_id(product_id)
            if product:
                instance.tenant_id = product.tenant_id
        if quantity is not None:
            instance.quantity = quantity

        instance.date = validated_data.get("date", instance.date)
        instance.save()
        return instance


class PartyMiniSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    business_name = serializers.CharField()


class PartyOpeningBalanceSerializer(serializers.ModelSerializer):
    customer = PartyMiniSerializer(read_only=True)
    supplier = PartyMiniSerializer(read_only=True)
    customer_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    supplier_id = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    tenant_id = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = PartyOpeningBalance
        fields = [
            "id",
            "tenant_id",
            "party_type",
            "customer",
            "customer_id",
            "supplier",
            "supplier_id",
            "date",
            "amount",
            "remarks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def _quantize_amount(self, value):
        return Decimal(str(value or 0)).quantize(Decimal("0.0001"))

    def validate_amount(self, value):
        amount = self._quantize_amount(value)
        if amount == 0:
            raise serializers.ValidationError("Opening amount cannot be zero.")
        return amount

    def _resolve_target_tenant_id(self, attrs, request, allowed_tenant_ids):
        if self.instance:
            return self.instance.tenant_id

        target_tenant_id = (
            (attrs.get("tenant_id") or "").strip()
            or getattr(request, "tenant_id", None)
            or ""
        )
        if not target_tenant_id:
            raise serializers.ValidationError({"tenant_id": "Dimension is required."})
        if target_tenant_id not in allowed_tenant_ids:
            raise serializers.ValidationError({"tenant_id": "Invalid dimension selected."})
        return target_tenant_id

    def validate(self, attrs):
        request = self.context["request"]
        tenant_ids = get_shared_tenant_ids(request)
        party_type = attrs.get("party_type") or getattr(self.instance, "party_type", None)
        customer_id = attrs.get("customer_id", getattr(self.instance, "customer_id", None))
        supplier_id = attrs.get("supplier_id", getattr(self.instance, "supplier_id", None))
        target_tenant_id = self._resolve_target_tenant_id(attrs, request, tenant_ids)

        if party_type == PartyOpeningBalance.PartyType.CUSTOMER:
            if not customer_id:
                raise serializers.ValidationError({"customer_id": "Customer is required."})
            if supplier_id:
                raise serializers.ValidationError({"supplier_id": "Supplier must be empty for customer openings."})
            try:
                customer = Customer.objects.get(
                    id=customer_id,
                    tenant_id__in=tenant_ids,
                    deleted_at__isnull=True,
                )
            except Customer.DoesNotExist:
                raise serializers.ValidationError({"customer_id": "Customer not found."})
            if not user_can_access_party(request.user, customer):
                raise serializers.ValidationError({"customer_id": "Customer not found."})
            attrs["customer"] = customer
            attrs["supplier"] = None
            attrs["_tenant_id"] = target_tenant_id
            duplicate_qs = PartyOpeningBalance.objects.filter(
                tenant_id=target_tenant_id,
                party_type=PartyOpeningBalance.PartyType.CUSTOMER,
                customer_id=customer.id,
                deleted_at__isnull=True,
            )
            if self.instance:
                duplicate_qs = duplicate_qs.exclude(pk=self.instance.pk)
            if duplicate_qs.exists():
                raise serializers.ValidationError(
                    {
                        "customer_id": (
                            "This customer already has an opening balance "
                            "for this dimension."
                        )
                    }
                )
        elif party_type == PartyOpeningBalance.PartyType.SUPPLIER:
            if not supplier_id:
                raise serializers.ValidationError({"supplier_id": "Supplier is required."})
            if customer_id:
                raise serializers.ValidationError({"customer_id": "Customer must be empty for supplier openings."})
            try:
                supplier = Supplier.objects.get(
                    id=supplier_id,
                    tenant_id__in=tenant_ids,
                    deleted_at__isnull=True,
                )
            except Supplier.DoesNotExist:
                raise serializers.ValidationError({"supplier_id": "Supplier not found."})
            if not user_can_access_party(request.user, supplier):
                raise serializers.ValidationError({"supplier_id": "Supplier not found."})
            attrs["supplier"] = supplier
            attrs["customer"] = None
            attrs["_tenant_id"] = target_tenant_id
            duplicate_qs = PartyOpeningBalance.objects.filter(
                tenant_id=target_tenant_id,
                party_type=PartyOpeningBalance.PartyType.SUPPLIER,
                supplier_id=supplier.id,
                deleted_at__isnull=True,
            )
            if self.instance:
                duplicate_qs = duplicate_qs.exclude(pk=self.instance.pk)
            if duplicate_qs.exists():
                raise serializers.ValidationError(
                    {
                        "supplier_id": (
                            "This supplier already has an opening balance "
                            "for this dimension."
                        )
                    }
                )
        else:
            raise serializers.ValidationError({"party_type": "Party type must be CUSTOMER or SUPPLIER."})

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        tenant_id = validated_data.pop("_tenant_id", None)
        validated_data.pop("customer_id", None)
        validated_data.pop("supplier_id", None)
        validated_data.pop("tenant_id", None)
        opening_balance = PartyOpeningBalance.objects.create(
            tenant_id=tenant_id,
            **validated_data,
        )
        sync_party_opening_balance_journal(opening_balance)
        return opening_balance

    @transaction.atomic
    def update(self, instance, validated_data):
        validated_data.pop("customer_id", None)
        validated_data.pop("supplier_id", None)
        validated_data.pop("_tenant_id", None)
        validated_data.pop("party_type", None)
        allowed_fields = {"date", "amount", "remarks"}
        for field, value in validated_data.items():
            if field in allowed_fields:
                setattr(instance, field, value)
        instance.save()
        sync_party_opening_balance_journal(instance)
        return instance


def compute_rate_list_prices(cost, percentage, discount_percent):
    cost = quantize_money(cost)
    percentage = Decimal(str(percentage or 0)).quantize(Decimal("0.01"))
    discount_percent = Decimal(str(discount_percent or 0)).quantize(Decimal("0.01"))
    trade_price = quantize_money(cost * (Decimal("1") + (percentage / Decimal("100"))))
    selling_price = quantize_money(
        trade_price * (Decimal("1") - (discount_percent / Decimal("100")))
    )
    return cost, percentage, discount_percent, trade_price, selling_price


class RateListGroupSerializer(SharedUniqueNameSerializer):
    duplicate_name_message = "Rate list group with this name already exists."

    class Meta:
        model = RateListGroup
        fields = "__all__"
        read_only_fields = ["tenant_id"]
        extra_kwargs = {"name": {"validators": []}}


class RateListLineSerializer(serializers.ModelSerializer):
    product_id = serializers.UUIDField()
    group_id = serializers.UUIDField(required=False, allow_null=True)
    group_name = serializers.CharField(source="group.name", read_only=True, allow_null=True)

    class Meta:
        model = RateListLine
        fields = [
            "id",
            "product_id",
            "group_id",
            "group_name",
            "sku",
            "product_name",
            "uom_name",
            "description",
            "cost",
            "percentage",
            "trade_price",
            "discount_percent",
            "selling_price",
            "include_in_print",
            "sort_order",
        ]
        read_only_fields = ["trade_price", "selling_price", "group_name"]

    def validate_product_id(self, value):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        product = Product.objects.filter(
            id=value,
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).first()
        if not product:
            raise serializers.ValidationError("Product not found")
        if product.product_type not in {
            "FINISHED_GOOD",
            "READY_MADE",
            "ASSEMBLY_PRODUCT",
            "MANUFACTURED",
        }:
            raise serializers.ValidationError(
                "Only finished goods and assembly products can be added to a rate list."
            )
        return value

    def validate_group_id(self, value):
        if value is None:
            return value
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        if not RateListGroup.objects.filter(
            id=value,
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).exists():
            raise serializers.ValidationError("Rate list group not found")
        return value

    def validate(self, attrs):
        cost = attrs.get("cost", 0)
        percentage = attrs.get("percentage", 0)
        discount_percent = attrs.get("discount_percent", 0)

        if Decimal(str(cost or 0)) < 0:
            raise serializers.ValidationError({"cost": "Cost cannot be negative."})
        if Decimal(str(percentage or 0)) < 0:
            raise serializers.ValidationError({"percentage": "Percentage cannot be negative."})
        if Decimal(str(discount_percent or 0)) < 0:
            raise serializers.ValidationError(
                {"discount_percent": "Discount percent cannot be negative."}
            )
        if Decimal(str(discount_percent or 0)) > 100:
            raise serializers.ValidationError(
                {"discount_percent": "Discount percent cannot exceed 100."}
            )

        cost, percentage, discount_percent, trade_price, selling_price = compute_rate_list_prices(
            cost, percentage, discount_percent
        )
        attrs["cost"] = cost
        attrs["percentage"] = percentage
        attrs["discount_percent"] = discount_percent
        attrs["trade_price"] = trade_price
        attrs["selling_price"] = selling_price
        return attrs


class RateListSerializer(serializers.ModelSerializer):
    lines = RateListLineSerializer(many=True)
    line_count = serializers.SerializerMethodField()

    class Meta:
        model = RateList
        fields = [
            "id",
            "tenant_id",
            "title",
            "list_date",
            "notes",
            "line_count",
            "lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["tenant_id", "line_count", "created_at", "updated_at"]

    def get_line_count(self, obj):
        if hasattr(obj, "_prefetched_objects_cache") and "lines" in obj._prefetched_objects_cache:
            return len([line for line in obj.lines.all() if line.deleted_at is None])
        return obj.lines.filter(deleted_at__isnull=True).count()

    def validate_lines(self, value):
        if not value:
            raise serializers.ValidationError("At least one line is required.")
        return value

    def to_representation(self, instance):
        data = super().to_representation(instance)
        active_lines = instance.lines.filter(deleted_at__isnull=True).select_related(
            "group", "product"
        )
        data["lines"] = RateListLineSerializer(active_lines, many=True).data
        return data

    def _resolve_line_snapshots(self, line_data, tenant_ids):
        product = Product.objects.filter(
            id=line_data["product_id"],
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        ).select_related("unit").first()
        if not product:
            raise serializers.ValidationError({"product_id": "Product not found"})

        group = None
        group_id = line_data.get("group_id")
        if group_id:
            group = RateListGroup.objects.filter(
                id=group_id,
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            ).first()
            if not group:
                raise serializers.ValidationError({"group_id": "Rate list group not found"})

        sku = (line_data.get("sku") or "").strip() or (product.sku or "")
        product_name = (line_data.get("product_name") or "").strip() or product.name
        uom_name = (line_data.get("uom_name") or "").strip()
        if not uom_name and product.unit_id:
            uom_name = product.unit.name if product.unit else ""

        return {
            "product": product,
            "group": group,
            "sku": sku,
            "product_name": product_name,
            "uom_name": uom_name,
            "description": line_data.get("description") or "",
            "cost": line_data["cost"],
            "percentage": line_data["percentage"],
            "trade_price": line_data["trade_price"],
            "discount_percent": line_data["discount_percent"],
            "selling_price": line_data["selling_price"],
            "include_in_print": line_data.get("include_in_print", True),
            "sort_order": line_data.get("sort_order", 0),
        }

    def _create_lines(self, rate_list, lines_data, tenant_id):
        tenant_ids = get_shared_tenant_ids(self.context["request"])
        for index, line_data in enumerate(lines_data):
            prepared = self._resolve_line_snapshots(line_data, tenant_ids)
            RateListLine.objects.create(
                tenant_id=tenant_id,
                rate_list=rate_list,
                product=prepared["product"],
                group=prepared["group"],
                sku=prepared["sku"],
                product_name=prepared["product_name"],
                uom_name=prepared["uom_name"],
                description=prepared["description"],
                cost=prepared["cost"],
                percentage=prepared["percentage"],
                trade_price=prepared["trade_price"],
                discount_percent=prepared["discount_percent"],
                selling_price=prepared["selling_price"],
                include_in_print=prepared["include_in_print"],
                sort_order=prepared.get("sort_order", index),
            )

    @transaction.atomic
    def create(self, validated_data):
        lines_data = validated_data.pop("lines", [])
        request = self.context["request"]
        # ViewSet.perform_create may pass tenant_id into save(); don't pass it twice.
        tenant_id = (
            validated_data.pop("tenant_id", None)
            or getattr(request, "tenant_id", None)
            or request.user.tenant_id
        )
        rate_list = RateList.objects.create(tenant_id=tenant_id, **validated_data)
        self._create_lines(rate_list, lines_data, tenant_id)
        return rate_list

    @transaction.atomic
    def update(self, instance, validated_data):
        lines_data = validated_data.pop("lines", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if lines_data is not None:
            instance.lines.filter(deleted_at__isnull=True).update(deleted_at=now())
            self._create_lines(instance, lines_data, instance.tenant_id)
        return instance
