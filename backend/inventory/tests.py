from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate
from types import SimpleNamespace

from accounts.models import Account, Dimension, User
from inventory.models import (
    Brand,
    Category,
    Customer,
    Product,
    ProductCostState,
    ProductStock,
    RawMaterial,
    Supplier,
    Unit,
    Warehouse,
)
from inventory.services import rebuild_product_costing
from inventory.serializers import (
    CategorySerializer,
    ProductSerializer,
    RawMaterialSerializer,
    UnitSerializer,
)
from inventory.views import (
    BrandViewSet,
    CategoryViewSet,
    CustomerViewSet,
    ProductViewSet,
    RawMaterialViewSet,
    SupplierViewSet,
    UnitViewSet,
)
from purchase.models import PurchaseInvoice, PurchaseInvoiceLine
from sales.models import SalesInvoice, SalesInvoiceLine


class ProductCoaDefaultsTests(TestCase):
    def setUp(self):
        self.tenant_id = "SAMS_TRADERS"
        self.user = User.objects.create_user(
            username="inventory-user",
            password="secret",
            tenant_id=self.tenant_id,
        )
        self.dimension, _ = Dimension.objects.update_or_create(
            code=self.tenant_id,
            defaults={
                "name": "Sams Traders",
                "sku_code": "AME",
                "is_active": True,
            },
        )
        self.user.allowed_dimensions.add(self.dimension)
        self.factory = APIRequestFactory()

        self.assets = Account.objects.create(
            tenant_id=self.tenant_id,
            code="1000",
            name="Assets",
            account_group=Account.AccountGroup.ASSET,
            account_nature=Account.AccountNature.DEBIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        self.inventory_account = Account.objects.create(
            tenant_id=self.tenant_id,
            code="1150",
            name="Inventory",
            parent=self.assets,
            account_group=Account.AccountGroup.ASSET,
            account_type=Account.AccountType.INVENTORY,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )

        self.revenue_root = Account.objects.create(
            tenant_id=self.tenant_id,
            code="4000",
            name="Revenue",
            account_group=Account.AccountGroup.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        self.revenue_account = Account.objects.create(
            tenant_id=self.tenant_id,
            code="4100",
            name="Sales Revenue",
            parent=self.revenue_root,
            account_group=Account.AccountGroup.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )

        self.cogs_root = Account.objects.create(
            tenant_id=self.tenant_id,
            code="5000",
            name="Cost of Sales",
            account_group=Account.AccountGroup.COGS,
            account_nature=Account.AccountNature.DEBIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        self.cogs_account = Account.objects.create(
            tenant_id=self.tenant_id,
            code="5100",
            name="COGS",
            parent=self.cogs_root,
            account_group=Account.AccountGroup.COGS,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )

        self.category = Category.objects.create(
            tenant_id=self.tenant_id,
            name="Shoes",
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            revenue_account=self.revenue_account,
        )
        self.brand = Brand.objects.create(tenant_id=self.tenant_id, name="Nike")
        self.unit = Unit.objects.create(tenant_id=self.tenant_id, name="Pair")

    def test_product_inherits_missing_coas_from_category(self):
        serializer = ProductSerializer(
            data={
                "name": "Runner",
                "product_type": "READY_MADE",
                "packaging_cost": "15.00",
                "brand": self.brand.id,
                "category": self.category.id,
                "unit": self.unit.id,
                "inventory_account": None,
                "cogs_account": None,
                "revenue_account": None,
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()

        self.assertEqual(product.inventory_account_id, self.inventory_account.id)
        self.assertEqual(product.cogs_account_id, self.cogs_account.id)
        self.assertEqual(product.revenue_account_id, self.revenue_account.id)
        self.assertEqual(product.brand_id, self.brand.id)
        self.assertEqual(product.unit_id, self.unit.id)
        self.assertEqual(product.sku, "AME - 0001")

    def test_product_sku_can_be_manual_or_auto_generated_from_dimension(self):
        manual_serializer = ProductSerializer(
            data={
                "name": "Manual SKU Product",
                "sku": "AME - 0099",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "unit": self.unit.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )
        self.assertTrue(manual_serializer.is_valid(), manual_serializer.errors)
        manual_product = manual_serializer.save()

        auto_serializer = ProductSerializer(
            data={
                "name": "Auto SKU Product",
                "product_type": "FINISHED_GOOD",
                "direct_price": "12.00",
                "unit": self.unit.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )
        self.assertTrue(auto_serializer.is_valid(), auto_serializer.errors)
        auto_product = auto_serializer.save()

        self.assertEqual(manual_product.sku, "AME - 0099")
        self.assertEqual(auto_product.sku, "AME - 0100")

    def test_product_update_persists_unit(self):
        product = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Boot",
            product_type="READY_MADE",
            packaging_cost="10.00",
            net_amount="10.00",
            category=self.category,
        )

        updated_unit = Unit.objects.create(tenant_id=self.tenant_id, name="Box")
        serializer = ProductSerializer(
            product,
            data={
                "name": product.name,
                "product_type": product.product_type,
                "packaging_cost": "10.00",
                "category": self.category.id,
                "unit": updated_unit.id,
                "inventory_account": None,
                "cogs_account": None,
                "revenue_account": None,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        updated_product = serializer.save()

        self.assertEqual(updated_product.unit_id, updated_unit.id)

    def test_product_accepts_shared_unit_from_another_tenant(self):
        other_dimension = Dimension.objects.create(
            code="OTHER_TENANT",
            name="Other Tenant",
            is_active=True,
        )
        self.user.allowed_dimensions.add(other_dimension)
        shared_unit = Unit.objects.create(tenant_id="OTHER_TENANT", name="Shared Box")
        serializer = ProductSerializer(
            data={
                "name": "Shared Unit Product",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "unit": shared_unit.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.unit_id, shared_unit.id)

    def test_assembly_product_can_use_assembly_product_component(self):
        component = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Inner Assembly",
            product_type="ASSEMBLY_PRODUCT",
            unit=self.unit,
            net_amount="25.00",
            confirmed_unit_cost="25.00",
        )
        serializer = ProductSerializer(
            data={
                "name": "Outer Assembly",
                "product_type": "ASSEMBLY_PRODUCT",
                "unit": self.unit.id,
                "materials": [
                    {
                        "component_type": "ASSEMBLY_PRODUCT",
                        "component_product_id": component.id,
                        "uom_id": self.unit.id,
                        "quantity": "2",
                        "rate": "25.00",
                    }
                ],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.materials.count(), 1)
        material = product.materials.first()
        self.assertEqual(material.component_type, "ASSEMBLY_PRODUCT")
        self.assertEqual(material.component_product_id, component.id)

    def test_unit_duplicate_name_returns_validation_error(self):
        Unit.objects.create(
            tenant_id=self.tenant_id,
            name="Carton",
            breakdown_unit="Piece",
        )
        serializer = UnitSerializer(
            data={
                "name": "Carton",
                "base_quantity": "1",
                "breakdown_unit": "Piece",
                "breakdown_quantity": "12",
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertFalse(serializer.is_valid())
        self.assertEqual(
            serializer.errors["name"][0],
            "Unit with this name already exists.",
        )

    def test_product_accepts_shared_category_and_maps_coa_defaults_to_current_tenant(self):
        other_dimension = Dimension.objects.create(
            code="OTHER_TENANT",
            name="Other Tenant",
            is_active=True,
        )
        self.user.allowed_dimensions.add(other_dimension)
        other_assets = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code="1000",
            name="Assets",
            account_group=Account.AccountGroup.ASSET,
            account_nature=Account.AccountNature.DEBIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        other_inventory = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code=self.inventory_account.code,
            name="Inventory",
            parent=other_assets,
            account_group=Account.AccountGroup.ASSET,
            account_type=Account.AccountType.INVENTORY,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        other_revenue_root = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code="4000",
            name="Revenue",
            account_group=Account.AccountGroup.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        other_revenue = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code=self.revenue_account.code,
            name="Sales Revenue",
            parent=other_revenue_root,
            account_group=Account.AccountGroup.REVENUE,
            account_type=Account.AccountType.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        other_cogs_root = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code="5000",
            name="Cost of Sales",
            account_group=Account.AccountGroup.COGS,
            account_nature=Account.AccountNature.DEBIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        other_cogs = Account.objects.create(
            tenant_id="OTHER_TENANT",
            code=self.cogs_account.code,
            name="COGS",
            parent=other_cogs_root,
            account_group=Account.AccountGroup.COGS,
            account_type=Account.AccountType.COGS,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        shared_category = Category.objects.create(
            tenant_id="OTHER_TENANT",
            name="Shared Category",
            inventory_account=other_inventory,
            cogs_account=other_cogs,
            revenue_account=other_revenue,
        )

        serializer = ProductSerializer(
            data={
                "name": "Shared Category Product",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "category": shared_category.id,
                "unit": self.unit.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.category_id, shared_category.id)
        self.assertEqual(product.inventory_account_id, self.inventory_account.id)
        self.assertEqual(product.cogs_account_id, self.cogs_account.id)
        self.assertEqual(product.revenue_account_id, self.revenue_account.id)

    def test_product_remaps_selected_accounts_to_same_code_in_product_dimension(self):
        other_dimension = Dimension.objects.create(
            code="AM_TRADERS",
            name="AM Traders",
            is_active=True,
        )
        self.user.allowed_dimensions.add(other_dimension)
        other_inventory = Account.objects.create(
            tenant_id="AM_TRADERS",
            code=self.inventory_account.code,
            name="Finished Goods",
            account_group=Account.AccountGroup.ASSET,
            account_type=Account.AccountType.INVENTORY,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        other_revenue = Account.objects.create(
            tenant_id="AM_TRADERS",
            code=self.revenue_account.code,
            name="Sales - Mops",
            account_group=Account.AccountGroup.REVENUE,
            account_type=Account.AccountType.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        other_cogs = Account.objects.create(
            tenant_id="AM_TRADERS",
            code=self.cogs_account.code,
            name="Sams - Mops",
            account_group=Account.AccountGroup.COGS,
            account_type=Account.AccountType.COGS,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )

        serializer = ProductSerializer(
            data={
                "name": "Wet Mop - 200 - Grey",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "unit": self.unit.id,
                "inventory_account": other_inventory.id,
                "cogs_account": other_cogs.id,
                "revenue_account": other_revenue.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.tenant_id, self.tenant_id)
        self.assertEqual(product.inventory_account_id, self.inventory_account.id)
        self.assertEqual(product.cogs_account_id, self.cogs_account.id)
        self.assertEqual(product.revenue_account_id, self.revenue_account.id)

    def test_product_clones_missing_coa_into_product_dimension(self):
        chemical_dimension = Dimension.objects.create(
            code="SE__CHEMICAL",
            name="Sams Enterprises - Chemicals",
            is_active=True,
        )
        self.user.allowed_dimensions.add(chemical_dimension)

        serializer = ProductSerializer(
            data={
                "name": "Chemical Finished Good",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "unit": self.unit.id,
                "inventory_account": self.inventory_account.id,
                "cogs_account": self.cogs_account.id,
                "revenue_account": self.revenue_account.id,
                "materials": [],
            },
            context={
                "request": SimpleNamespace(
                    user=self.user,
                    tenant_id="SE__CHEMICAL",
                )
            },
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.tenant_id, "SE__CHEMICAL")
        self.assertEqual(product.inventory_account.tenant_id, "SE__CHEMICAL")
        self.assertEqual(product.inventory_account.code, self.inventory_account.code)
        self.assertEqual(product.cogs_account.tenant_id, "SE__CHEMICAL")
        self.assertEqual(product.cogs_account.code, self.cogs_account.code)
        self.assertEqual(product.revenue_account.tenant_id, "SE__CHEMICAL")
        self.assertEqual(product.revenue_account.code, self.revenue_account.code)
        self.assertNotEqual(product.inventory_account_id, self.inventory_account.id)

    def test_product_update_can_change_dimension(self):
        chemical_dimension = Dimension.objects.create(
            code="SE__CHEMICAL",
            name="Sams Enterprises - Chemicals",
            sku_code="CHE",
            is_active=True,
        )
        self.user.allowed_dimensions.add(chemical_dimension)
        product = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Move Me",
            product_type="FINISHED_GOOD",
            direct_price="10.00",
            net_amount="10.00",
            sku="AME - 0007",
            category=self.category,
            inventory_account=self.inventory_account,
            cogs_account=self.cogs_account,
            revenue_account=self.revenue_account,
        )

        serializer = ProductSerializer(
            product,
            data={
                "name": product.name,
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "tenant_id": "SE__CHEMICAL",
                "category": self.category.id,
                "inventory_account": self.inventory_account.id,
                "cogs_account": self.cogs_account.id,
                "revenue_account": self.revenue_account.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        updated = serializer.save()
        self.assertEqual(updated.tenant_id, "SE__CHEMICAL")
        self.assertEqual(updated.inventory_account.tenant_id, "SE__CHEMICAL")
        self.assertEqual(updated.cogs_account.tenant_id, "SE__CHEMICAL")
        self.assertEqual(updated.revenue_account.tenant_id, "SE__CHEMICAL")

    def test_product_create_rejects_blank_dimension(self):
        self.user.tenant_id = ""
        self.user.save(update_fields=["tenant_id"])
        serializer = ProductSerializer(
            data={
                "name": "No Dimension Product",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "tenant_id": "",
                "unit": self.unit.id,
                "inventory_account": self.inventory_account.id,
                "cogs_account": self.cogs_account.id,
                "revenue_account": self.revenue_account.id,
                "materials": [],
            },
            context={
                "request": SimpleNamespace(user=self.user, tenant_id="")
            },
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("tenant_id", serializer.errors)

    def test_product_create_uses_selected_dimension(self):
        serializer = ProductSerializer(
            data={
                "name": "Dimensioned Product",
                "product_type": "FINISHED_GOOD",
                "direct_price": "10.00",
                "tenant_id": self.tenant_id,
                "unit": self.unit.id,
                "inventory_account": self.inventory_account.id,
                "cogs_account": self.cogs_account.id,
                "revenue_account": self.revenue_account.id,
                "materials": [],
            },
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        product = serializer.save()
        self.assertEqual(product.tenant_id, self.tenant_id)

    def test_category_duplicate_name_returns_validation_error_across_owned_dimensions(self):
        other_dimension = Dimension.objects.create(
            code="OTHER_TENANT",
            name="Other Tenant",
            is_active=True,
        )
        self.user.allowed_dimensions.add(other_dimension)
        Category.objects.create(tenant_id="OTHER_TENANT", name="Packaging")
        serializer = CategorySerializer(
            data={"name": "Packaging"},
            context={"request": SimpleNamespace(user=self.user)},
        )

        self.assertFalse(serializer.is_valid())
        self.assertEqual(
            serializer.errors["name"][0],
            "Category with this name already exists.",
        )

    def test_brand_unit_and_category_lists_include_records_from_users_allowed_dimensions(self):
        other_dimension = Dimension.objects.create(
            code="OTHER_TENANT",
            name="Other Tenant",
            is_active=True,
        )
        self.user.allowed_dimensions.add(other_dimension)
        brand = Brand.objects.create(tenant_id="OTHER_TENANT", name="Shared Brand")
        category = Category.objects.create(tenant_id="OTHER_TENANT", name="Shared Category")
        unit = Unit.objects.create(
            tenant_id="OTHER_TENANT",
            name="Shared Carton",
            breakdown_unit="Piece",
        )

        brand_request = self.factory.get("/inventory/brands/")
        force_authenticate(brand_request, user=self.user)
        brand_response = BrandViewSet.as_view({"get": "list"})(brand_request)
        brand_items = brand_response.data.get("data", brand_response.data)
        brand_ids = {item["id"] for item in brand_items}

        unit_request = self.factory.get("/inventory/units/")
        force_authenticate(unit_request, user=self.user)
        unit_response = UnitViewSet.as_view({"get": "list"})(unit_request)
        unit_items = unit_response.data.get("data", unit_response.data)
        unit_ids = {item["id"] for item in unit_items}

        category_request = self.factory.get("/inventory/categories/")
        force_authenticate(category_request, user=self.user)
        category_response = CategoryViewSet.as_view({"get": "list"})(category_request)
        category_items = category_response.data.get("data", category_response.data)
        category_ids = {item["id"] for item in category_items}

        self.assertIn(str(brand.id), brand_ids)
        self.assertIn(str(category.id), category_ids)
        self.assertIn(str(unit.id), unit_ids)

    def test_brand_unit_and_category_lists_do_not_include_unowned_dimensions(self):
        brand = Brand.objects.create(tenant_id="UNOWNED_TENANT", name="Hidden Brand")
        category = Category.objects.create(
            tenant_id="UNOWNED_TENANT",
            name="Hidden Category",
        )
        unit = Unit.objects.create(
            tenant_id="UNOWNED_TENANT",
            name="Hidden Carton",
            breakdown_unit="Piece",
        )

        brand_request = self.factory.get("/inventory/brands/")
        force_authenticate(brand_request, user=self.user)
        brand_response = BrandViewSet.as_view({"get": "list"})(brand_request)
        brand_items = brand_response.data.get("data", brand_response.data)
        brand_ids = {item["id"] for item in brand_items}

        unit_request = self.factory.get("/inventory/units/")
        force_authenticate(unit_request, user=self.user)
        unit_response = UnitViewSet.as_view({"get": "list"})(unit_request)
        unit_items = unit_response.data.get("data", unit_response.data)
        unit_ids = {item["id"] for item in unit_items}

        category_request = self.factory.get("/inventory/categories/")
        force_authenticate(category_request, user=self.user)
        category_response = CategoryViewSet.as_view({"get": "list"})(category_request)
        category_items = category_response.data.get("data", category_response.data)
        category_ids = {item["id"] for item in category_items}

        self.assertNotIn(str(brand.id), brand_ids)
        self.assertNotIn(str(category.id), category_ids)
        self.assertNotIn(str(unit.id), unit_ids)

    def test_product_moving_average_cost_updates_sale_profit(self):
        warehouse = Warehouse.objects.create(
            tenant_id=self.tenant_id,
            name="Main Warehouse",
            location="Main",
        )
        supplier = Supplier.objects.create(
            tenant_id=self.tenant_id,
            name="Supplier",
            business_name="Supplier",
            phone_number="123",
            address="Address",
        )
        customer = Customer.objects.create(
            tenant_id=self.tenant_id,
            name="Customer",
            business_name="Customer",
            phone_number="123",
            address="Address",
        )
        product = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Finished Item",
            product_type="FINISHED_GOOD",
            direct_price="25.00",
            net_amount="25.00",
            unit=self.unit,
        )
        purchase_invoice = PurchaseInvoice.objects.create(
            tenant_id=self.tenant_id,
            invoice_number="PINV-T1",
            date="2026-05-01",
            supplier=supplier,
            warehouse=warehouse,
            gross_amount="100.00",
            net_amount="100.00",
        )
        PurchaseInvoiceLine.objects.create(
            tenant_id=self.tenant_id,
            invoice=purchase_invoice,
            item_type="FINISHED_GOOD",
            product=product,
            quantity="10.00",
            rate="10.00",
            amount="100.00",
            total_amount="100.00",
        )
        sales_invoice = SalesInvoice.objects.create(
            tenant_id=self.tenant_id,
            invoice_number="SINV-T1",
            date="2026-05-02",
            customer=customer,
            warehouse=warehouse,
            gross_amount="45.00",
            net_amount="45.00",
        )
        sale_line = SalesInvoiceLine.objects.create(
            tenant_id=self.tenant_id,
            invoice=sales_invoice,
            product=product,
            quantity="3.00",
            rate="15.00",
            amount="45.00",
            total_amount="45.00",
        )

        rebuild_product_costing(self.tenant_id, [product.id])

        sale_line.refresh_from_db()
        state = ProductCostState.objects.get(
            tenant_id=self.tenant_id,
            product=product,
            deleted_at__isnull=True,
        )
        self.assertEqual(str(sale_line.cost_used), "10.0000")
        self.assertEqual(str(sale_line.cost_total), "30.00")
        self.assertEqual(str(sale_line.profit), "15.00")
        self.assertEqual(str(state.total_quantity), "7.0000")
        self.assertEqual(str(state.total_value), "70.00")
        self.assertEqual(str(state.average_cost), "10.0000")

    def test_product_delete_allows_zero_quantity_stock_row(self):
        warehouse = Warehouse.objects.create(
            tenant_id=self.tenant_id,
            name="Delete Warehouse",
            location="Main",
        )
        product = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Unused Product",
            product_type="FINISHED_GOOD",
            direct_price="10.00",
            net_amount="10.00",
            unit=self.unit,
        )
        ProductStock.objects.create(
            tenant_id=self.tenant_id,
            warehouse=warehouse,
            product=product,
            quantity="0.00",
        )

        request = self.factory.delete(f"/api/inventory/products/{product.id}/")
        force_authenticate(request, user=self.user)
        response = ProductViewSet.as_view({"delete": "destroy"})(request, pk=str(product.id))

        self.assertEqual(response.status_code, 200)
        product.refresh_from_db()
        self.assertIsNotNone(product.deleted_at)
        self.assertFalse(
            ProductStock.objects.filter(
                tenant_id=self.tenant_id,
                product=product,
                deleted_at__isnull=True,
            ).exists()
        )

    def test_apply_category_coa_defaults_only_fills_missing_product_fields(self):
        custom_revenue = Account.objects.create(
            tenant_id=self.tenant_id,
            code="4110",
            name="Custom Revenue",
            parent=self.revenue_root,
            account_group=Account.AccountGroup.REVENUE,
            account_nature=Account.AccountNature.CREDIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )
        product = Product.objects.create(
            tenant_id=self.tenant_id,
            name="Boot",
            product_type="READY_MADE",
            packaging_cost="10.00",
            net_amount="10.00",
            category=self.category,
            revenue_account=custom_revenue,
        )

        request = self.factory.post(
            f"/api/inventory/categories/{self.category.id}/apply-coa-defaults/"
        )
        force_authenticate(request, user=self.user)
        response = CategoryViewSet.as_view({"post": "apply_coa_defaults"})(
            request, pk=str(self.category.id)
        )

        self.assertEqual(response.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.inventory_account_id, self.inventory_account.id)
        self.assertEqual(product.cogs_account_id, self.cogs_account.id)
        self.assertEqual(product.revenue_account_id, custom_revenue.id)


class RawMaterialDropdownOptionsTests(TestCase):
    def setUp(self):
        self.am_tenant = "AM_TRADERS"
        self.sams_tenant = "SAMS_TRADERS"
        self.user = User.objects.create_user(
            username="rm-options-user",
            password="secret",
            tenant_id=self.am_tenant,
        )
        am_dimension, _ = Dimension.objects.update_or_create(
            code=self.am_tenant,
            defaults={"name": "AM Traders", "is_active": True},
        )
        sams_dimension, _ = Dimension.objects.update_or_create(
            code=self.sams_tenant,
            defaults={"name": "Sams Traders", "is_active": True},
        )
        self.user.allowed_dimensions.add(am_dimension, sams_dimension)
        self.factory = APIRequestFactory()

        self.am_brand = Brand.objects.create(tenant_id=self.am_tenant, name="AM")
        self.am_category = Category.objects.create(
            tenant_id=self.am_tenant, name="Pure"
        )
        self.am_unit = Unit.objects.create(tenant_id=self.am_tenant, name="KG")
        self.sams_brand = Brand.objects.create(tenant_id=self.sams_tenant, name="SAMS")
        self.sams_category = Category.objects.create(
            tenant_id=self.sams_tenant, name="Plastic"
        )
        self.sams_unit = Unit.objects.create(tenant_id=self.sams_tenant, name="PC")

    def _create_raw_material(self, tenant_id, name, brand, category, unit):
        return RawMaterial.objects.create(
            tenant_id=tenant_id,
            name=name,
            brand=brand,
            category=category,
            purchase_unit=unit,
            selling_unit=unit,
            purchase_price="0.00",
        )

    def _options_request(self, tenant_ids):
        request = self.factory.get("/api/inventory/raw-materials/options/")
        force_authenticate(request, user=self.user)
        request.tenant_id = tenant_ids[0]
        request.tenant_ids = list(tenant_ids)
        request.user.tenant_id = tenant_ids[0]
        return request

    def test_options_return_every_raw_material_in_selected_dimension(self):
        names = [
            "AS",
            "PP",
            "PP-Super",
            "PP - Random",
            "Melamine Tray Set 3 in 1",
            "Melamine Tray Set 4 in 1",
            "Wire Clip for Cloth Pegs",
        ]
        for name in names:
            self._create_raw_material(
                self.am_tenant, name, self.am_brand, self.am_category, self.am_unit
            )
        self._create_raw_material(
            self.sams_tenant,
            "SAMS Only Yarn",
            self.sams_brand,
            self.sams_category,
            self.sams_unit,
        )

        response = RawMaterialViewSet.as_view({"get": "dropdown_options"})(
            self._options_request([self.am_tenant])
        )

        self.assertEqual(response.status_code, 200)
        payload = response.data["data"]
        returned_names = {item["name"] for item in payload}
        self.assertEqual(returned_names, set(names))
        self.assertTrue(all(item["tenant_id"] == self.am_tenant for item in payload))
        self.assertEqual(payload[0]["brand_name"], "AM")
        self.assertEqual(payload[0]["category_name"], "Pure")

    def test_options_are_not_paginated_past_default_page_size(self):
        for index in range(25):
            self._create_raw_material(
                self.am_tenant,
                f"Resin {index:02d}",
                self.am_brand,
                self.am_category,
                self.am_unit,
            )

        response = RawMaterialViewSet.as_view({"get": "dropdown_options"})(
            self._options_request([self.am_tenant])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["data"]), 25)

    def test_options_include_all_selected_dimensions(self):
        self._create_raw_material(
            self.am_tenant, "AM PP", self.am_brand, self.am_category, self.am_unit
        )
        self._create_raw_material(
            self.sams_tenant,
            "SAMS Yarn",
            self.sams_brand,
            self.sams_category,
            self.sams_unit,
        )

        response = RawMaterialViewSet.as_view({"get": "dropdown_options"})(
            self._options_request([self.am_tenant, self.sams_tenant])
        )

        self.assertEqual(response.status_code, 200)
        names = {item["name"] for item in response.data["data"]}
        self.assertEqual(names, {"AM PP", "SAMS Yarn"})

    def test_raw_material_update_can_change_dimension(self):
        raw_material = self._create_raw_material(
            self.am_tenant, "PP", self.am_brand, self.am_category, self.am_unit
        )
        serializer = RawMaterialSerializer(
            raw_material,
            data={
                "name": "PP",
                "brand": self.am_brand.id,
                "category": self.am_category.id,
                "purchase_unit": self.am_unit.id,
                "purchase_price": "0.00",
                "tenant_id": self.sams_tenant,
            },
            context={
                "request": SimpleNamespace(
                    user=self.user,
                    tenant_id=self.am_tenant,
                )
            },
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        updated = serializer.save()
        self.assertEqual(updated.tenant_id, self.sams_tenant)

    def test_raw_material_create_rejects_blank_dimension(self):
        self.user.tenant_id = ""
        self.user.save(update_fields=["tenant_id"])
        serializer = RawMaterialSerializer(
            data={
                "name": "No Dimension Yarn",
                "brand": self.am_brand.id,
                "category": self.am_category.id,
                "purchase_unit": self.am_unit.id,
                "purchase_price": "0.00",
                "tenant_id": "",
            },
            context={
                "request": SimpleNamespace(user=self.user, tenant_id="")
            },
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("tenant_id", serializer.errors)


class PartyCreatorVisibilityTests(TestCase):
    def setUp(self):
        self.tenant_id = "SAMS_TRADERS"
        self.admin = User.objects.create_user(
            username="party-admin",
            password="secret",
            tenant_id=self.tenant_id,
        )
        self.staff = User.objects.create_user(
            username="party-staff",
            password="secret",
            tenant_id=self.tenant_id,
            parent_user=self.admin,
            ui_permissions=["customers", "suppliers"],
        )
        self.other_staff = User.objects.create_user(
            username="party-staff-other",
            password="secret",
            tenant_id=self.tenant_id,
            parent_user=self.admin,
            ui_permissions=["customers", "suppliers"],
        )
        self.partner = User.objects.create_user(
            username="party-partner",
            password="secret",
            tenant_id=self.tenant_id,
            parent_user=self.admin,
            tenant_role="Partner",
            ui_permissions=["customers", "suppliers"],
        )
        dimension, _ = Dimension.objects.update_or_create(
            code=self.tenant_id,
            defaults={"name": "Sams Traders", "is_active": True},
        )
        self.admin.allowed_dimensions.add(dimension)
        self.staff.allowed_dimensions.add(dimension)
        self.other_staff.allowed_dimensions.add(dimension)
        self.partner.allowed_dimensions.add(dimension)
        self.factory = APIRequestFactory()
        assets = Account.objects.create(
            tenant_id=self.tenant_id,
            code="1000",
            name="Assets",
            account_group=Account.AccountGroup.ASSET,
            account_nature=Account.AccountNature.DEBIT,
            level=1,
            is_postable=False,
            is_active=True,
            sort_order=0,
        )
        Account.objects.create(
            tenant_id=self.tenant_id,
            code="1140",
            name="A/c Receivables",
            parent=assets,
            account_group=Account.AccountGroup.ASSET,
            account_type=Account.AccountType.RECEIVABLE,
            account_nature=Account.AccountNature.DEBIT,
            level=2,
            is_postable=True,
            is_active=True,
            sort_order=0,
        )

        self.admin_customer = Customer.objects.create(
            tenant_id=self.tenant_id,
            name="Admin Customer",
            business_name="Admin Customer",
            address="Admin Address",
            created_by=self.admin,
        )
        self.staff_customer = Customer.objects.create(
            tenant_id=self.tenant_id,
            name="Mustafa",
            business_name="Mustafa",
            address="Staff Address",
            created_by=self.staff,
        )
        self.admin_supplier = Supplier.objects.create(
            tenant_id=self.tenant_id,
            name="Admin Supplier",
            business_name="Admin Supplier",
            address="Admin Address",
            created_by=self.admin,
        )
        self.staff_supplier = Supplier.objects.create(
            tenant_id=self.tenant_id,
            name="Mustafa Traders",
            business_name="Mustafa Traders",
            address="Staff Address",
            created_by=self.staff,
        )

    def _list_ids(self, viewset, user, path):
        request = self.factory.get(path)
        force_authenticate(request, user=user)
        request.tenant_id = self.tenant_id
        request.tenant_ids = [self.tenant_id]
        response = viewset.as_view({"get": "list"})(request)
        self.assertEqual(response.status_code, 200)
        items = response.data.get("data", response.data)
        return {str(item["id"]) for item in items}

    def _option_ids(self, viewset, user, path):
        request = self.factory.get(path)
        force_authenticate(request, user=user)
        request.tenant_id = self.tenant_id
        request.tenant_ids = [self.tenant_id]
        response = viewset.as_view({"get": "dropdown_options"})(request)
        self.assertEqual(response.status_code, 200)
        return {str(item["id"]) for item in response.data.get("data", [])}

    def test_staff_sees_only_own_customers_and_suppliers(self):
        customer_ids = self._list_ids(
            CustomerViewSet, self.staff, "/inventory/customers/"
        )
        supplier_ids = self._list_ids(
            SupplierViewSet, self.staff, "/inventory/suppliers/"
        )
        self.assertEqual(customer_ids, {str(self.staff_customer.id)})
        self.assertEqual(supplier_ids, {str(self.staff_supplier.id)})

        customer_option_ids = self._option_ids(
            CustomerViewSet, self.staff, "/inventory/customers/options/"
        )
        supplier_option_ids = self._option_ids(
            SupplierViewSet, self.staff, "/inventory/suppliers/options/"
        )
        self.assertEqual(customer_option_ids, {str(self.staff_customer.id)})
        self.assertEqual(supplier_option_ids, {str(self.staff_supplier.id)})

    def test_admin_sees_every_customer_and_supplier(self):
        customer_ids = self._list_ids(
            CustomerViewSet, self.admin, "/inventory/customers/"
        )
        supplier_ids = self._list_ids(
            SupplierViewSet, self.admin, "/inventory/suppliers/"
        )
        self.assertEqual(
            customer_ids,
            {str(self.admin_customer.id), str(self.staff_customer.id)},
        )
        self.assertEqual(
            supplier_ids,
            {str(self.admin_supplier.id), str(self.staff_supplier.id)},
        )

    def test_partner_sees_every_customer_and_supplier(self):
        customer_ids = self._list_ids(
            CustomerViewSet, self.partner, "/inventory/customers/"
        )
        supplier_ids = self._list_ids(
            SupplierViewSet, self.partner, "/inventory/suppliers/"
        )
        self.assertEqual(
            customer_ids,
            {str(self.admin_customer.id), str(self.staff_customer.id)},
        )
        self.assertEqual(
            supplier_ids,
            {str(self.admin_supplier.id), str(self.staff_supplier.id)},
        )

        customer_option_ids = self._option_ids(
            CustomerViewSet, self.partner, "/inventory/customers/options/"
        )
        supplier_option_ids = self._option_ids(
            SupplierViewSet, self.partner, "/inventory/suppliers/options/"
        )
        self.assertEqual(
            customer_option_ids,
            {str(self.admin_customer.id), str(self.staff_customer.id)},
        )
        self.assertEqual(
            supplier_option_ids,
            {str(self.admin_supplier.id), str(self.staff_supplier.id)},
        )

    def test_partner_can_open_a_customer_created_by_someone_else(self):
        request = self.factory.get(
            f"/inventory/customers/{self.admin_customer.id}/"
        )
        force_authenticate(request, user=self.partner)
        request.tenant_id = self.tenant_id
        request.tenant_ids = [self.tenant_id]
        response = CustomerViewSet.as_view({"get": "retrieve"})(
            request, pk=str(self.admin_customer.id)
        )
        self.assertEqual(response.status_code, 200)

        staff_request = self.factory.get(
            f"/inventory/customers/{self.admin_customer.id}/"
        )
        force_authenticate(staff_request, user=self.staff)
        staff_request.tenant_id = self.tenant_id
        staff_request.tenant_ids = [self.tenant_id]
        staff_response = CustomerViewSet.as_view({"get": "retrieve"})(
            staff_request, pk=str(self.admin_customer.id)
        )
        self.assertEqual(staff_response.status_code, 404)

    def test_partner_still_has_limited_module_rights(self):
        self.assertTrue(self.partner.parent_user_id)
        self.assertEqual(self.partner.ui_permissions, ["customers", "suppliers"])
        self.assertNotIn("accounts", self.partner.ui_permissions)
        self.assertNotIn("journal_vouchers", self.partner.ui_permissions)

    def test_other_staff_cannot_see_someone_elses_parties(self):
        customer_ids = self._list_ids(
            CustomerViewSet, self.other_staff, "/inventory/customers/"
        )
        supplier_ids = self._list_ids(
            SupplierViewSet, self.other_staff, "/inventory/suppliers/"
        )
        self.assertEqual(customer_ids, set())
        self.assertEqual(supplier_ids, set())

    def test_staff_create_sets_created_by(self):
        request = self.factory.post(
            "/inventory/customers/",
            {
                "name": "New Party",
                "business_name": "New Party",
                "address": "New Address",
            },
            format="json",
        )
        force_authenticate(request, user=self.staff)
        request.tenant_id = self.tenant_id
        request.tenant_ids = [self.tenant_id]
        response = CustomerViewSet.as_view({"post": "create"})(request)
        self.assertEqual(response.status_code, 201)
        created = Customer.objects.get(business_name="New Party")
        self.assertEqual(created.created_by_id, self.staff.id)
