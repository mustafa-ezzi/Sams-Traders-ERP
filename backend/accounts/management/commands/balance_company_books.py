from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.dimensions import ensure_account_in_dimension
from accounts.journal import (
    _due_from_account,
    _due_to_account,
    sync_expense_journal,
    sync_purchase_bank_payment_journal,
    sync_purchase_invoice_journal,
    sync_purchase_return_journal,
    sync_sales_bank_receipt_journal,
    sync_sales_invoice_journal,
    sync_sales_return_journal,
)
from accounts.models import Account, Expense, ExpenseLine
from accounts.reporting import build_balance_sheet_report
from inventory.models import Category, Product, RawMaterial
from purchase.models import PurchaseBankPayment, PurchaseInvoice, PurchaseReturn
from sales.models import SalesBankReceipt, SalesInvoice, SalesReturn


TENANTS = ["AM_TRADERS", "SAMS_TRADERS", "SE_-_CHEMICAL"]
EXPENSE_PARENTS = ("6200", "6300")


def _map_account(account, tenant_id):
    if account is None or not tenant_id or account.tenant_id == tenant_id:
        return account
    mapped = ensure_account_in_dimension(account, tenant_id)
    if mapped and mapped.tenant_id == tenant_id and mapped.is_active and mapped.deleted_at is None:
        if mapped.is_postable or not account.is_postable:
            return mapped
    return account


class Command(BaseCommand):
    help = "Repair cross-company account links and repost journals so each company balances."

    def handle(self, *args, **options):
        with transaction.atomic():
            for tenant_id in TENANTS:
                _due_from_account(tenant_id)
                _due_to_account(tenant_id)
                self._open_expense_parents(tenant_id)
            self._clone_missing_expense_accounts()
            self._repair_master_accounts()
            self._move_parent_expense_lines()
            self._repair_expense_lines()

        self._sync("purchase invoices", PurchaseInvoice.objects.filter(deleted_at__isnull=True).select_related("supplier"), sync_purchase_invoice_journal)
        self._sync("purchase returns", PurchaseReturn.objects.filter(deleted_at__isnull=True).select_related("supplier"), sync_purchase_return_journal)
        self._sync(
            "purchase payments",
            PurchaseBankPayment.objects.filter(deleted_at__isnull=True).select_related("bank_account").prefetch_related(
                "lines__supplier", "lines__purchase_invoice", "lines__party_opening_balance"
            ),
            sync_purchase_bank_payment_journal,
        )
        self._sync("sales invoices", SalesInvoice.objects.filter(deleted_at__isnull=True).select_related("customer"), sync_sales_invoice_journal)
        self._sync("sales returns", SalesReturn.objects.filter(deleted_at__isnull=True).select_related("customer"), sync_sales_return_journal)
        self._sync(
            "sales receipts",
            SalesBankReceipt.objects.filter(deleted_at__isnull=True).prefetch_related(
                "lines__customer", "lines__sales_invoice", "lines__party_opening_balance", "lines__bank_account"
            ),
            sync_sales_bank_receipt_journal,
        )
        self._sync(
            "expenses",
            Expense.objects.filter(deleted_at__isnull=True).prefetch_related("lines__bank_account", "lines__expense_account"),
            sync_expense_journal,
        )

        as_of = date(2027, 1, 1)
        for label, tenant_ids in [("ALL", TENANTS)] + [(tenant, [tenant]) for tenant in TENANTS]:
            summary = build_balance_sheet_report(tenant_ids, as_of)["summary"]
            self.stdout.write(
                f"{label} difference {summary['difference']} balanced {summary['is_balanced']}"
            )

    def _open_expense_parents(self, tenant_id):
        for code in EXPENSE_PARENTS:
            account = Account.objects.filter(
                tenant_id=tenant_id,
                code=code,
                deleted_at__isnull=True,
            ).first()
            if account and account.is_postable and not account.children.filter(deleted_at__isnull=True).exists():
                account.is_postable = False
                account.save(update_fields=["is_postable", "updated_at"])
                self.stdout.write(f"Opened parent {tenant_id} {code}")

    def _clone_missing_expense_accounts(self):
        needed = set()
        for line in ExpenseLine.objects.filter(
            deleted_at__isnull=True,
            expense__deleted_at__isnull=True,
            tenant_id__in=TENANTS,
        ).select_related("expense_account"):
            if line.expense_account.tenant_id != line.tenant_id:
                needed.add((line.tenant_id, line.expense_account_id))
        for tenant_id, account_id in needed:
            source = Account.objects.select_related("parent").get(id=account_id)
            mapped = ensure_account_in_dimension(source, tenant_id)
            self.stdout.write(
                f"Expense account {source.code} for {tenant_id} -> "
                f"{getattr(mapped, 'tenant_id', None)} {getattr(mapped, 'code', None)}"
            )

    def _repair_master_accounts(self):
        for raw_material in RawMaterial.objects.filter(
            deleted_at__isnull=True,
            tenant_id__in=TENANTS,
        ).select_related("inventory_account"):
            mapped = _map_account(raw_material.inventory_account, raw_material.tenant_id)
            if mapped and raw_material.inventory_account_id != mapped.id:
                raw_material.inventory_account = mapped
                raw_material.save(update_fields=["inventory_account", "updated_at"])

        for product in Product.objects.filter(
            deleted_at__isnull=True,
            tenant_id__in=TENANTS,
        ).select_related("inventory_account", "cogs_account", "revenue_account"):
            changed = []
            for field_name in ("inventory_account", "cogs_account", "revenue_account"):
                mapped = _map_account(getattr(product, field_name), product.tenant_id)
                if mapped and getattr(product, f"{field_name}_id") != mapped.id:
                    setattr(product, field_name, mapped)
                    changed.append(field_name)
            if changed:
                product.save(update_fields=[*changed, "updated_at"])

        for category in Category.objects.filter(
            deleted_at__isnull=True,
            tenant_id__in=TENANTS,
        ).select_related("inventory_account", "cogs_account", "revenue_account"):
            changed = []
            for field_name in ("inventory_account", "cogs_account", "revenue_account"):
                mapped = _map_account(getattr(category, field_name), category.tenant_id)
                if mapped and getattr(category, f"{field_name}_id") != mapped.id:
                    setattr(category, field_name, mapped)
                    changed.append(field_name)
            if changed:
                category.save(update_fields=[*changed, "updated_at"])

    def _move_parent_expense_lines(self):
        replacements = {
            ("SAMS_TRADERS", "6200"): ("6201", "Variable Expenses"),
            ("SAMS_TRADERS", "6300"): ("6301", "Variable Fixed Expenses"),
        }
        for (tenant_id, parent_code), (leaf_code, leaf_name) in replacements.items():
            parent = Account.objects.filter(
                tenant_id=tenant_id,
                code=parent_code,
                deleted_at__isnull=True,
            ).first()
            if parent is None:
                continue
            leaf = Account.objects.filter(
                tenant_id=tenant_id,
                code=leaf_code,
                deleted_at__isnull=True,
            ).first()
            if leaf is None:
                leaf = Account.objects.create(
                    tenant_id=tenant_id,
                    code=leaf_code,
                    name=leaf_name,
                    parent=parent,
                    account_group=parent.account_group,
                    account_type=parent.account_type,
                    account_nature=parent.account_nature,
                    level=(parent.level or 1) + 1,
                    is_postable=True,
                    is_active=True,
                    sort_order=parent.sort_order + 1,
                )
            updated = ExpenseLine.objects.filter(
                deleted_at__isnull=True,
                tenant_id=tenant_id,
                expense_account=parent,
            ).update(expense_account=leaf)
            self.stdout.write(f"Moved {updated} {tenant_id} expense lines from {parent_code} to {leaf_code}")

    def _repair_expense_lines(self):
        updated = 0
        for line in ExpenseLine.objects.filter(
            deleted_at__isnull=True,
            expense__deleted_at__isnull=True,
            tenant_id__in=TENANTS,
        ).select_related("expense_account"):
            mapped = _map_account(line.expense_account, line.tenant_id)
            if mapped and line.expense_account_id != mapped.id:
                line.expense_account = mapped
                line.save(update_fields=["expense_account", "updated_at"])
                updated += 1
        self.stdout.write(f"Remapped {updated} expense lines onto their own company")

    def _sync(self, label, queryset, sync_fn):
        count = 0
        for document in queryset.iterator(chunk_size=100):
            sync_fn(document)
            count += 1
            if count % 25 == 0:
                self.stdout.write(f"Reposted {count} {label}")
                self.stdout.flush()
        self.stdout.write(f"Reposted {count} {label}")
        self.stdout.flush()
