"""UI module keys assignable to tenant child users. Dimensions & support are intentionally excluded."""

TENANT_UI_PERMISSION_KEYS = frozenset(
    {
        "dashboard",
        "purchase_invoices",
        "purchase_invoices_read",
        "purchase_returns",
        "purchase_returns_read",
        "opening_stock",
        "suppliers",
        "sales_invoices",
        "sales_invoices_read",
        "sales_orders",
        "sales_orders_read",
        "sales_returns",
        "sales_returns_read",
        "customers",
        "salesmen",
        "purchase_bank_payments",
        "purchase_bank_payments_read",
        "sales_bank_receipts",
        "sales_bank_receipts_read",
        "salesman_commission_payments",
        "salesman_commission_payments_read",
        "expenses",
        "journal_vouchers",
        "bank_transfers",
        "reports_balance_sheet",
        "reports_profit_loss",
        "reports_trial_balance",
        "reports_general_ledger",
        "reports_day_book",
        "reports_cash_flow",
        "reports_intercompany_cash",
        "reports_account_statement",
        "reports_comparative_profit_loss",
        "reports_expense_analysis",
        "reports_ledger",
        "reports_party_ledger",
        "reports_coa_completeness",
        "reports_aging",
        "reports_sales",
        "reports_salesman",
        "reports_inventory",
        "masters_units",
        "masters_brands",
        "masters_categories",
        "rate_list_groups",
        "rate_list",
        "rate_list_read",
        "warehouses",
        "raw_materials",
        "products",
        "production",
        "accounts",
    }
)

# Write key -> read-only companion for sales/purchase documents (+ rate lists).
DOCUMENT_READ_WRITE_MODULES = {
    "purchase_invoices": "purchase_invoices_read",
    "purchase_returns": "purchase_returns_read",
    "purchase_bank_payments": "purchase_bank_payments_read",
    "sales_invoices": "sales_invoices_read",
    "sales_orders": "sales_orders_read",
    "sales_returns": "sales_returns_read",
    "sales_bank_receipts": "sales_bank_receipts_read",
    "salesman_commission_payments": "salesman_commission_payments_read",
    "rate_list": "rate_list_read",
}


def normalize_ui_permissions(raw):
    if not raw:
        return []
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(x).strip() for x in raw if str(x).strip() in TENANT_UI_PERMISSION_KEYS]
