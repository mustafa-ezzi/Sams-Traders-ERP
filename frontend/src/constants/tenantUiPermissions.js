/**
 * Module keys for tenant child users (must match backend accounts.tenant_ui_permissions).
 * Dimensions & support are not listed — they are never assignable to children.
 *
 * Document modules with read/write: write key = full access; `*_read` = view-only
 * (hidden in checkbox lists; controlled via Off / Read / Read+write select).
 */
export const DOCUMENT_READ_WRITE_MODULES = {
  purchase_invoices: "purchase_invoices_read",
  purchase_returns: "purchase_returns_read",
  purchase_bank_payments: "purchase_bank_payments_read",
  sales_invoices: "sales_invoices_read",
  sales_orders: "sales_orders_read",
  sales_returns: "sales_returns_read",
  sales_bank_receipts: "sales_bank_receipts_read",
  salesman_commission_payments: "salesman_commission_payments_read",
  rate_list: "rate_list_read",
};

export const TENANT_UI_PERMISSION_GROUPS = [
  {
    label: "Core",
    keys: [{ id: "dashboard", label: "Dashboard" }],
  },
  {
    label: "Purchase",
    keys: [
      { id: "purchase_invoices", label: "Purchase invoices", accessMode: true },
      {
        id: "purchase_invoices_read",
        label: "Purchase invoices (read only)",
        hidden: true,
      },
      { id: "purchase_returns", label: "Purchase returns", accessMode: true },
      {
        id: "purchase_returns_read",
        label: "Purchase returns (read only)",
        hidden: true,
      },
      { id: "opening_stock", label: "Opening stock" },
      { id: "suppliers", label: "Suppliers" },
    ],
  },
  {
    label: "Sales",
    keys: [
      { id: "sales_invoices", label: "Sales invoices", accessMode: true },
      {
        id: "sales_invoices_read",
        label: "Sales invoices (read only)",
        hidden: true,
      },
      { id: "sales_orders", label: "Sales orders", accessMode: true },
      {
        id: "sales_orders_read",
        label: "Sales orders (read only)",
        hidden: true,
      },
      { id: "sales_returns", label: "Sales returns", accessMode: true },
      {
        id: "sales_returns_read",
        label: "Sales returns (read only)",
        hidden: true,
      },
      { id: "customers", label: "Customers" },
      { id: "salesmen", label: "Salesmen" },
    ],
  },
  {
    label: "Bank & expenses",
    keys: [
      {
        id: "purchase_bank_payments",
        label: "Bank payments (purchase)",
        accessMode: true,
      },
      {
        id: "purchase_bank_payments_read",
        label: "Bank payments (purchase) (read only)",
        hidden: true,
      },
      {
        id: "sales_bank_receipts",
        label: "Bank receipts (sales)",
        accessMode: true,
      },
      {
        id: "sales_bank_receipts_read",
        label: "Bank receipts (sales) (read only)",
        hidden: true,
      },
      {
        id: "salesman_commission_payments",
        label: "Salesman commission vouchers",
        accessMode: true,
      },
      {
        id: "salesman_commission_payments_read",
        label: "Salesman commission vouchers (read only)",
        hidden: true,
      },
      { id: "expenses", label: "Expenses" },
      { id: "journal_vouchers", label: "Journal vouchers" },
      { id: "bank_transfers", label: "Bank transfers" },
    ],
  },
  {
    label: "Reports",
    keys: [
      { id: "reports_balance_sheet", label: "Balance sheet" },
      { id: "reports_profit_loss", label: "Profit & loss" },
      { id: "reports_trial_balance", label: "Trial balance" },
      { id: "reports_general_ledger", label: "General ledger" },
      { id: "reports_day_book", label: "Day book" },
      { id: "reports_cash_flow", label: "Cash flow summary" },
      { id: "reports_intercompany_cash", label: "Inter-company cash" },
      { id: "reports_account_statement", label: "Account statement" },
      { id: "reports_comparative_profit_loss", label: "Comparative P&L" },
      { id: "reports_expense_analysis", label: "Expense analysis" },
      { id: "reports_ledger", label: "Ledger reports" },
      { id: "reports_party_ledger", label: "Party ledger" },
      { id: "reports_coa_completeness", label: "COA completeness" },
      { id: "reports_aging", label: "Aging (AR / AP)" },
      { id: "reports_sales", label: "Sales reports" },
      { id: "reports_salesman", label: "Salesman commissions" },
      { id: "reports_inventory", label: "Inventory stock reports" },
    ],
  },
  {
    label: "Admin / masters",
    keys: [
      { id: "masters_units", label: "Units" },
      { id: "masters_brands", label: "Brands" },
      { id: "masters_categories", label: "Categories" },
      { id: "rate_list_groups", label: "Rate list groups" },
      { id: "rate_list", label: "Rate lists", accessMode: true },
      { id: "rate_list_read", label: "Rate lists (read only)", hidden: true },
      { id: "warehouses", label: "Warehouses" },
      { id: "raw_materials", label: "Raw materials" },
      { id: "products", label: "Products" },
      { id: "production", label: "Production" },
      { id: "accounts", label: "Chart of accounts" },
    ],
  },
];

export const ALL_TENANT_UI_KEYS = TENANT_UI_PERMISSION_GROUPS.flatMap((g) =>
  g.keys.map((k) => k.id),
);

export function getModuleAccessMode(uiPermissions, writeKey) {
  const readKey = DOCUMENT_READ_WRITE_MODULES[writeKey];
  const perms = uiPermissions || [];
  if (perms.includes(writeKey)) return "write";
  if (readKey && perms.includes(readKey)) return "read";
  return "none";
}

export function setModuleAccessMode(uiPermissions, writeKey, mode) {
  const readKey = DOCUMENT_READ_WRITE_MODULES[writeKey];
  const set = new Set(uiPermissions || []);
  set.delete(writeKey);
  if (readKey) set.delete(readKey);
  if (mode === "read" && readKey) {
    set.add(readKey);
  } else if (mode === "write") {
    if (readKey) set.add(readKey);
    set.add(writeKey);
  }
  return [...set];
}
