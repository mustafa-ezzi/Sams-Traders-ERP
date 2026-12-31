from collections import defaultdict
from decimal import Decimal
from datetime import date, timedelta

from django.db.models import Prefetch, Q, Sum
from django.db.models.functions import Coalesce

from accounts.models import Account, Dimension, ExpenseLine, JournalEntry, JournalLine, BankTransfer
from sales.models import SalesBankReceiptLine


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.0001"))


def _accounts_for_balance_reports(tenant_ids, as_of_date=None):
    """Active COA rows plus any inactive/deleted-safe rows that still have journal activity."""
    base_qs = Account.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
    ).select_related("parent")

    active_ids = set(base_qs.filter(is_active=True).values_list("id", flat=True))

    activity_qs = JournalLine.objects.filter(
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        account__tenant_id__in=tenant_ids,
        account__deleted_at__isnull=True,
    )
    if as_of_date is not None:
        activity_qs = activity_qs.filter(journal_entry__date__lte=as_of_date)

    activity_ids = set(activity_qs.values_list("account_id", flat=True).distinct())
    return list(base_qs.filter(id__in=(active_ids | activity_ids)).order_by("code"))


def _raw_journal_totals(tenant_ids, *, as_of_date=None, from_date=None, to_date=None):
    """Sum raw journal debits/credits for integrity checks."""
    queryset = JournalLine.objects.filter(
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        account__tenant_id__in=tenant_ids,
        account__deleted_at__isnull=True,
    )
    if as_of_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=as_of_date)
    if from_date is not None:
        queryset = queryset.filter(journal_entry__date__gte=from_date)
    if to_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=to_date)

    totals = queryset.aggregate(
        debit=Coalesce(Sum("debit"), Decimal("0.00")),
        credit=Coalesce(Sum("credit"), Decimal("0.00")),
    )
    debit = _money(totals["debit"])
    credit = _money(totals["credit"])
    return {
        "total_debit": debit,
        "total_credit": credit,
        "difference": _money(debit - credit),
    }


def _serialize_line(line, show_tenant=False):
    entry = line.journal_entry
    return {
        "id": entry.reference,
        "date": entry.date.isoformat() if hasattr(entry.date, "isoformat") else str(entry.date),
        "tenant": entry.tenant_id if show_tenant else "",
        "document_type": entry.document_type,
        "people_type": line.people_type or entry.people_type or "",
        "remarks": line.line_description or entry.description or "",
        "debit": str(_money(line.debit)),
        "credit": str(_money(line.credit)),
        "source_type": entry.source_type or "",
        "source_id": str(entry.source_id) if entry.source_id else "",
    }


def get_account_balance(account, as_of_date=None):
    """Current ledger balance for a single postable account."""
    queryset = JournalLine.objects.filter(
        account_id=account.id,
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
    )
    if as_of_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=as_of_date)

    totals = queryset.aggregate(
        debit=Coalesce(Sum("debit"), Decimal("0.00")),
        credit=Coalesce(Sum("credit"), Decimal("0.00")),
    )
    return _balance_for_account(
        account,
        _money(totals["debit"]),
        _money(totals["credit"]),
    )


def _party_lines_queryset(tenant_ids, people_type, people_name):
    return JournalLine.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        people_type=people_type,
        people_name=people_name,
    ).select_related("journal_entry", "account")


def build_party_balance_map(tenant_ids, partner_type):
    """Outstanding balances keyed by party business name, matching ledger grand totals."""
    people_type = "Customer" if partner_type == "customer" else "Supplier"
    rows = (
        JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            people_type=people_type,
        )
        .values("people_name")
        .annotate(
            debit=Coalesce(Sum("debit"), Decimal("0")),
            credit=Coalesce(Sum("credit"), Decimal("0")),
        )
    )
    balances = {}
    for row in rows:
        name = row["people_name"] or ""
        debit = Decimal(row["debit"] or 0)
        credit = Decimal(row["credit"] or 0)
        # Party ledger inverts journal sides: customer outstanding is journal debit - credit.
        if partner_type == "customer":
            balances[name] = str(_money(debit - credit))
        else:
            balances[name] = str(_money(credit - debit))
    return balances


def _journal_net_before(queryset, before_date):
    """Control-account net (debit - credit) for lines dated before before_date."""
    totals = queryset.filter(journal_entry__date__lt=before_date).aggregate(
        debit=Coalesce(Sum("debit"), Decimal("0.00")),
        credit=Coalesce(Sum("credit"), Decimal("0.00")),
    )
    return _money(totals["debit"]) - _money(totals["credit"])


def _opening_balance_row(as_of_date, debit, credit, *, invert_for_party=False, show_tenant=False):
    """Synthetic brought-forward row so prior activity (including openings) stays visible."""
    journal_debit = _money(debit)
    journal_credit = _money(credit)
    if invert_for_party:
        display_debit = journal_credit
        display_credit = journal_debit
    else:
        display_debit = journal_debit
        display_credit = journal_credit

    row = {
        "id": "BF-OPENING",
        "date": as_of_date.isoformat() if hasattr(as_of_date, "isoformat") else str(as_of_date),
        "document_type": "Opening Balance",
        "people_type": "",
        "remarks": "Brought forward",
        "debit": str(display_debit),
        "credit": str(display_credit),
    }
    if show_tenant:
        row["tenant"] = ""
    return row


def build_ledger_report(tenant_ids, ledger_type, ledger_key, from_date, to_date, title=""):
    show_tenant = len(tenant_ids) > 1
    queryset = JournalLine.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        journal_entry__date__gte=from_date,
        journal_entry__date__lte=to_date,
    ).select_related("journal_entry", "account")

    prior_queryset = None
    if ledger_type == "supplier":
        party_filter = {
            "people_type": "Supplier",
            "people_name": ledger_key["business_name"],
        }
        queryset = queryset.filter(**party_filter)
        prior_queryset = _party_lines_queryset(
            tenant_ids, "Supplier", ledger_key["business_name"]
        )
    elif ledger_type == "customer":
        party_filter = {
            "people_type": "Customer",
            "people_name": ledger_key["business_name"],
        }
        queryset = queryset.filter(**party_filter)
        prior_queryset = _party_lines_queryset(
            tenant_ids, "Customer", ledger_key["business_name"]
        )
    else:
        accounts = Account.objects.filter(
            tenant_id__in=tenant_ids,
            code=ledger_key["code"],
            deleted_at__isnull=True,
        ).values_list("id", flat=True)
        queryset = queryset.filter(account_id__in=list(accounts))
        prior_queryset = JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            account_id__in=list(accounts),
        )

    rows = []
    journal_net = _journal_net_before(prior_queryset, from_date)
    if journal_net != 0:
        # GL view: positive net ? debit brought forward, negative ? credit.
        bf_debit = _money(max(Decimal("0.00"), journal_net))
        bf_credit = _money(max(Decimal("0.00"), -journal_net))
        rows.append(
            _opening_balance_row(
                from_date,
                bf_debit,
                bf_credit,
                invert_for_party=False,
                show_tenant=show_tenant,
            )
        )

    rows.extend([_serialize_line(line, show_tenant=show_tenant) for line in queryset])
    rows.sort(key=lambda row: (row["date"], row["document_type"], row["id"]))

    total_debit = sum(Decimal(row["debit"]) for row in rows)
    total_credit = sum(Decimal(row["credit"]) for row in rows)

    return {
        "title": title,
        "rows": rows,
        "total_debit": str(_money(total_debit)),
        "total_credit": str(_money(total_credit)),
    }


def _party_ledger_document_key(entry):
    """Group multi-dimension journal lines of one voucher into a single statement row."""
    if entry.source_type and entry.source_id:
        return (
            "source",
            entry.source_type,
            str(entry.source_id),
            entry.date.isoformat() if hasattr(entry.date, "isoformat") else str(entry.date),
        )
    return (
        "ref",
        entry.date.isoformat() if hasattr(entry.date, "isoformat") else str(entry.date),
        entry.reference or "",
        entry.document_type or "Journal Voucher",
    )


def _merge_party_ledger_remarks(existing, incoming):
    parts = []
    for value in (existing, incoming):
        text = str(value or "").strip()
        if text and text not in parts:
            parts.append(text)
    return " / ".join(parts) if parts else ""


def build_party_ledger_report(
    tenant_ids,
    partner_type,
    partner_name,
    from_date=None,
    to_date=None,
):
    """
    Party statement for a customer or supplier.

    Includes Opening Balance journals and a brought-forward opening row when
    from_date excludes earlier activity (including party opening accounts).

    Mixed-dimension invoices/receipts post one AR line per company; those lines
    are combined into a single statement row per voucher.
    """
    people_type = "Customer" if partner_type == "customer" else "Supplier"
    if partner_type == "customer":
        summary_labels = [
            "Opening Balance",
            "Sales Invoice",
            "Sales Return",
            "Bank Receipt",
            "Journal Voucher",
        ]
    else:
        summary_labels = [
            "Opening Balance",
            "Purchase Invoice",
            "Purchase Return",
            "Bank Payment",
            "Journal Voucher",
        ]

    base_queryset = _party_lines_queryset(tenant_ids, people_type, partner_name)
    queryset = base_queryset
    if from_date:
        queryset = queryset.filter(journal_entry__date__gte=from_date)
    if to_date:
        queryset = queryset.filter(journal_entry__date__lte=to_date)

    rows = []
    document_totals = {label: Decimal("0.00") for label in summary_labels}
    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")

    def _accumulate_row(row):
        nonlocal total_debit, total_credit
        display_debit = _money(row["debit"])
        display_credit = _money(row["credit"])
        document_type = row["document_type"] or "Journal Voucher"
        if document_type in document_totals:
            document_totals[document_type] += display_debit + display_credit
        total_debit += display_debit
        total_credit += display_credit
        rows.append(row)

    if from_date:
        journal_net = _journal_net_before(base_queryset, from_date)
        if journal_net != 0:
            # Invert to party-statement side: customer receivable ? credit,
            # supplier payable ? debit (matching control-account journal invert).
            bf_journal_debit = _money(max(Decimal("0.00"), journal_net))
            bf_journal_credit = _money(max(Decimal("0.00"), -journal_net))
            _accumulate_row(
                _opening_balance_row(
                    from_date,
                    bf_journal_debit,
                    bf_journal_credit,
                    invert_for_party=True,
                )
            )

    merged_rows = {}
    merged_order = []
    for line in queryset.order_by(
        "journal_entry__date", "journal_entry__reference", "created_at"
    ):
        entry = line.journal_entry
        # Party ledger is shown from the party statement perspective,
        # so we invert the control-account journal direction.
        display_debit = _money(line.credit)
        display_credit = _money(line.debit)
        key = _party_ledger_document_key(entry)
        remarks = line.line_description or entry.description or ""
        if key not in merged_rows:
            merged_rows[key] = {
                "id": entry.reference,
                "document_type": entry.document_type or "Journal Voucher",
                "date": entry.date.isoformat(),
                "remarks": remarks,
                "debit": str(display_debit),
                "credit": str(display_credit),
                "source_type": entry.source_type or "",
                "source_id": str(entry.source_id) if entry.source_id else "",
            }
            merged_order.append(key)
        else:
            current = merged_rows[key]
            current["debit"] = str(_money(Decimal(current["debit"]) + display_debit))
            current["credit"] = str(_money(Decimal(current["credit"]) + display_credit))
            current["remarks"] = _merge_party_ledger_remarks(current["remarks"], remarks)

    for key in merged_order:
        _accumulate_row(merged_rows[key])

    # Net outstanding from party-statement columns:
    # customer invoices/credits increase credit; receipts/advances increase debit.
    # supplier invoices increase debit; payments increase credit.
    if partner_type == "customer":
        running = Decimal("0.00")
        for row in rows:
            running = _money(
                running + Decimal(str(row["credit"])) - Decimal(str(row["debit"]))
            )
            row["balance"] = str(running)
        grand_total = _money(total_credit - total_debit)
    else:
        running = Decimal("0.00")
        for row in rows:
            running = _money(
                running + Decimal(str(row["debit"])) - Decimal(str(row["credit"]))
            )
            row["balance"] = str(running)
        grand_total = _money(total_debit - total_credit)

    return {
        "rows": rows,
        "summary": {
            "document_totals": [
                {
                    "label": label,
                    "amount": str(_money(document_totals.get(label, Decimal("0.00")))),
                }
                for label in summary_labels
            ],
            "grand_total": str(grand_total),
            "total_debit": str(_money(total_debit)),
            "total_credit": str(_money(total_credit)),
        },
    }


def _balance_for_account(account, debit_total, credit_total):
    if account.account_nature == Account.AccountNature.DEBIT:
        return _money(debit_total - credit_total)
    return _money(credit_total - debit_total)


def _profit_and_loss_contribution(account, debit_total, credit_total):
    balance = _balance_for_account(account, debit_total, credit_total)
    if account.account_nature == Account.AccountNature.CREDIT:
        return balance
    return _money(balance * Decimal("-1"))


def _expand_accounts_with_display_parents(accounts, group):
    """Include missing parent tiers so inactive header accounts still appear in reports."""
    scoped_accounts = [account for account in accounts if account.account_group == group]
    known_ids = {account.id for account in scoped_accounts}
    extra_parents = []

    for account in list(scoped_accounts):
        parent_id = account.parent_id
        while parent_id and parent_id not in known_ids:
            parent = (
                Account.objects.filter(
                    id=parent_id,
                    account_group=group,
                    deleted_at__isnull=True,
                )
                .first()
            )
            if not parent:
                break
            extra_parents.append(parent)
            known_ids.add(parent.id)
            parent_id = parent.parent_id

    return scoped_accounts + extra_parents


def _build_balance_section(accounts, balance_map, group):
    scoped_accounts = _expand_accounts_with_display_parents(accounts, group)
    node_map = {}
    roots = []

    for account in scoped_accounts:
        node_map[account.id] = {
            "id": str(account.id),
            "code": account.code,
            "name": account.name,
            "level": account.level,
            "is_postable": account.is_postable,
            "is_synthetic": False,
            "direct_balance": balance_map.get(account.id, Decimal("0.00")),
            "children": [],
        }

    for account in scoped_accounts:
        node = node_map[account.id]
        if account.parent_id and account.parent_id in node_map:
            node_map[account.parent_id]["children"].append(node)
        else:
            roots.append(node)

    roots.sort(key=lambda item: item["code"])

    def finalize(node):
        node["children"].sort(key=lambda item: item["code"])
        children_total = sum((finalize(child) for child in node["children"]), Decimal("0.00"))
        total_balance = _money(node["direct_balance"] + children_total)
        node["balance"] = total_balance
        node["display_balance"] = str(total_balance)
        return total_balance

    for root in roots:
        finalize(root)

    flat_rows = []

    def flatten(node, depth=0):
        flat_rows.append(
            {
                "id": node["id"],
                "code": node["code"],
                "name": node["name"],
                "level": node["level"],
                "depth": depth,
                "is_postable": node["is_postable"],
                "is_synthetic": node["is_synthetic"],
                "balance": node["display_balance"],
            }
        )
        for child in node["children"]:
            flatten(child, depth + 1)

    for root in roots:
        flatten(root)

    section_total = _money(
        sum(Decimal(row["balance"]) for row in flat_rows if row["depth"] == 0)
    )

    return {
        "rows": flat_rows,
        "total": str(section_total),
    }


_PNL_ACCOUNT_GROUPS = [
    Account.AccountGroup.REVENUE,
    Account.AccountGroup.COGS,
    Account.AccountGroup.EXPENSE,
    Account.AccountGroup.TAX,
    Account.AccountGroup.PURCHASE,
]


def _accounts_for_profit_and_loss_reports(tenant_ids, from_date, to_date):
    """P&L COA for the selected dimensions, plus foreign heads used by those lines.

    Mixed expense vouchers often debit another dimension's shared expense head
    while JournalLine.tenant_id is the company that incurred the cost. The
    native COA of the selected tenants would miss those amounts.
    """
    native = Account.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        account_group__in=_PNL_ACCOUNT_GROUPS,
    )
    active_ids = set(native.filter(is_active=True).values_list("id", flat=True))
    activity_ids = set(
        JournalLine.objects.filter(
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            tenant_id__in=tenant_ids,
            account__deleted_at__isnull=True,
            account__account_group__in=_PNL_ACCOUNT_GROUPS,
            journal_entry__date__gte=from_date,
            journal_entry__date__lte=to_date,
        ).values_list("account_id", flat=True)
    )
    return list(
        Account.objects.filter(
            id__in=(active_ids | activity_ids),
            deleted_at__isnull=True,
        )
        .select_related("parent")
        .order_by("code")
    )


def _journal_line_totals_for_profit_and_loss(
    tenant_ids, account_ids, *, from_date=None, to_date=None
):
    """Sum income-statement activity by journal line dimension, not COA tenant."""
    if not account_ids:
        return {}

    queryset = JournalLine.objects.filter(
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        account_id__in=account_ids,
        tenant_id__in=tenant_ids,
    )
    if from_date is not None:
        queryset = queryset.filter(journal_entry__date__gte=from_date)
    if to_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=to_date)

    return {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in queryset.values("account_id").annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }


def build_profit_and_loss_report(tenant_ids, from_date, to_date):
    """Profit & Loss (income statement) for a date range.

    Net Profit = Revenue - COGS - Expenses - Tax - Purchases, which keeps the
    figure consistent with the Balance Sheet's "unclosed profit/loss" line.

    Operating amounts follow JournalLine.tenant_id so mixed AM/SAMS expense
    receipts are reported for the company that incurred each line.
    """
    accounts = _accounts_for_profit_and_loss_reports(tenant_ids, from_date, to_date)
    account_ids = [account.id for account in accounts]
    line_totals = _journal_line_totals_for_profit_and_loss(
        tenant_ids,
        account_ids,
        from_date=from_date,
        to_date=to_date,
    )

    balance_map = {}
    for account in accounts:
        totals = line_totals.get(
            account.id,
            {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
        )
        balance_map[account.id] = _balance_for_account(
            account,
            totals["debit"],
            totals["credit"],
        )

    revenue = _build_balance_section(accounts, balance_map, Account.AccountGroup.REVENUE)
    cogs = _build_balance_section(accounts, balance_map, Account.AccountGroup.COGS)
    expense = _build_balance_section(accounts, balance_map, Account.AccountGroup.EXPENSE)
    tax = _build_balance_section(accounts, balance_map, Account.AccountGroup.TAX)
    purchase = _build_balance_section(accounts, balance_map, Account.AccountGroup.PURCHASE)

    total_revenue = _money(revenue["total"])
    total_cogs = _money(cogs["total"])
    total_expense = _money(expense["total"])
    total_tax = _money(tax["total"])
    total_purchase = _money(purchase["total"])
    gross_profit = _money(total_revenue - total_cogs)
    total_operating = _money(total_expense + total_tax + total_purchase)
    net_profit = _money(gross_profit - total_operating)

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "revenue": revenue,
        "cogs": cogs,
        "expense": expense,
        "tax": tax,
        "purchase": purchase,
        "summary": {
            "total_revenue": str(total_revenue),
            "total_cogs": str(total_cogs),
            "gross_profit": str(gross_profit),
            "total_expense": str(total_expense),
            "total_tax": str(total_tax),
            "total_purchase": str(total_purchase),
            "total_operating": str(total_operating),
            "net_profit": str(net_profit),
            "is_profit": net_profit >= Decimal("0.00"),
        },
    }


def build_balance_sheet_report(tenant_ids, as_of_date):
    accounts = _accounts_for_balance_reports(tenant_ids, as_of_date)

    account_ids = [account.id for account in accounts]
    line_totals = _journal_line_totals_for_accounts(
        tenant_ids,
        account_ids,
        as_of_date=as_of_date,
    )

    balance_map = {}
    for account in accounts:
        totals = line_totals.get(
            account.id,
            {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
        )
        balance_map[account.id] = _balance_for_account(
            account,
            totals["debit"],
            totals["credit"],
        )

    pl_report = build_profit_and_loss_report(
        tenant_ids,
        date(1900, 1, 1),
        as_of_date,
    )
    unclosed_profit_loss = _money(pl_report["summary"]["net_profit"])
    journal_integrity = _raw_journal_totals(tenant_ids, as_of_date=as_of_date)

    assets = _build_balance_section(accounts, balance_map, Account.AccountGroup.ASSET)
    liabilities = _build_balance_section(accounts, balance_map, Account.AccountGroup.LIABILITY)
    equity = _build_balance_section(accounts, balance_map, Account.AccountGroup.EQUITY)

    if unclosed_profit_loss != Decimal("0.00"):
        equity_rows = list(equity["rows"])
        equity_rows.append(
            {
                "id": "unclosed-profit-loss",
                "code": "",
                "name": "Unclosed Profit / Loss",
                "level": 2,
                "depth": 1,
                "is_postable": False,
                "is_synthetic": True,
                "balance": str(unclosed_profit_loss),
            }
        )
        equity = {**equity, "rows": equity_rows}

    total_assets = _money(assets["total"])
    total_liabilities = _money(liabilities["total"])
    total_equity = _money(equity["total"])
    # Current-period (unclosed) profit/loss belongs to the owners until it is
    # closed into Retained Earnings, so it must sit on the equity side for the
    # accounting equation (Assets = Liabilities + Equity + Net Income) to hold.
    total_liabilities_and_equity = _money(
        total_liabilities + total_equity + unclosed_profit_loss
    )
    difference = _money(total_assets - total_liabilities_and_equity)

    return {
        "as_of_date": as_of_date.isoformat(),
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "summary": {
            "total_assets": str(total_assets),
            "total_liabilities": str(total_liabilities),
            "total_equity": str(total_equity),
            "total_liabilities_and_equity": str(total_liabilities_and_equity),
            "unclosed_profit_loss": str(unclosed_profit_loss),
            "difference": str(difference),
            "is_balanced": difference == Decimal("0.00"),
            "journal_integrity": {
                "total_debit": str(journal_integrity["total_debit"]),
                "total_credit": str(journal_integrity["total_credit"]),
                "difference": str(journal_integrity["difference"]),
                "is_balanced": journal_integrity["difference"] == Decimal("0.00"),
            },
        },
    }


AGING_BUCKET_KEYS = (
    "current",
    "days_1_30",
    "days_31_60",
    "days_61_90",
    "days_91_120",
    "over_120",
)

AGING_BUCKET_LABELS = {
    "current": "Current",
    "days_1_30": "1?30 Days",
    "days_31_60": "31?60 Days",
    "days_61_90": "61?90 Days",
    "days_91_120": "91?120 Days",
    "over_120": "Over 120 Days",
}


def _empty_aging_buckets():
    return {key: Decimal("0.00") for key in AGING_BUCKET_KEYS}


def _aging_bucket_for_days(days_overdue):
    if days_overdue <= 0:
        return "current"
    if days_overdue <= 30:
        return "days_1_30"
    if days_overdue <= 60:
        return "days_31_60"
    if days_overdue <= 90:
        return "days_61_90"
    if days_overdue <= 120:
        return "days_91_120"
    return "over_120"


def _dimension_name_map(tenant_ids):
    return {
        row["code"]: row["name"]
        for row in Dimension.objects.filter(code__in=tenant_ids).values("code", "name")
    }


def _allocated_invoice_amount(invoice, amount, scoped_line_total):
    if not invoice.gross_amount:
        return Decimal("0.00")
    return _money((_money(amount) * _money(scoped_line_total)) / invoice.gross_amount)


def _sales_invoice_line_totals(invoice, tenant_ids):
    return {
        row["tenant_id"]: _money(row["total"])
        for row in invoice.lines.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        )
        .values("tenant_id")
        .annotate(total=Coalesce(Sum("total_amount"), Decimal("0.00")))
    }


def _purchase_invoice_line_totals(invoice, tenant_ids):
    return {
        row["tenant_id"]: _money(row["total"])
        for row in invoice.lines.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        )
        .values("tenant_id")
        .annotate(total=Coalesce(Sum("total_amount"), Decimal("0.00")))
    }


def _party_opening_document_number(opening_balance):
    from accounts.journal import _party_opening_reference

    return _party_opening_reference(opening_balance)


def _ensure_aging_party_row(party_map, *, party, tenant_id, dimension_names):
    party_id = str(party.id)
    party_key = (tenant_id, party_id)
    if party_key not in party_map:
        party_map[party_key] = {
            "party_id": party_id,
            "party_name": party.business_name or party.name or "",
            "tenant_id": tenant_id,
            "dimension_name": dimension_names.get(tenant_id, tenant_id),
            "buckets": _empty_aging_buckets(),
            "total": Decimal("0.00"),
            "invoice_count": 0,
        }
    return party_map[party_key]


def _normalize_aging_party_name(name):
    return " ".join(str(name or "").strip().casefold().split())


def _group_aging_party_rows(party_rows):
    """
    Keep same-named parties across dimensions adjacent, then append a Combined row.
    Sorted by party name, then dimension (not by outstanding amount).

    Each row also carries group_total / group_buckets so client sorting by amount
    can order whole party groups together.
    """
    if not party_rows:
        return []

    ordered = sorted(
        party_rows,
        key=lambda row: (
            _normalize_aging_party_name(row.get("party_name")),
            str(row.get("dimension_name") or row.get("tenant_id") or "").casefold(),
            str(row.get("party_id") or ""),
        ),
    )

    grouped = []
    sort_index = 0
    index = 0
    while index < len(ordered):
        name_key = _normalize_aging_party_name(ordered[index].get("party_name"))
        group = []
        while index < len(ordered) and _normalize_aging_party_name(
            ordered[index].get("party_name")
        ) == name_key:
            group.append(ordered[index])
            index += 1

        group_buckets = _empty_aging_buckets()
        group_total = Decimal("0.00")
        for row in group:
            for key in AGING_BUCKET_KEYS:
                group_buckets[key] = _money(
                    group_buckets[key] + _money(row["buckets"][key])
                )
            group_total = _money(group_total + _money(row["total"]))

        is_multi = len(group) > 1
        for within_index, row in enumerate(group):
            row["is_combined"] = False
            # Highlight multi-dimension Combined rows AND single-dimension parties.
            row["is_highlighted"] = not is_multi
            row["group_key"] = name_key
            row["group_total"] = group_total
            row["group_buckets"] = dict(group_buckets)
            row["within_group_index"] = within_index
            row["sort_index"] = sort_index
            sort_index += 1
            grouped.append(row)

        if is_multi:
            invoice_count = sum(int(row.get("invoice_count") or 0) for row in group)
            grouped.append(
                {
                    "party_id": f"combined:{name_key}",
                    "party_name": group[0].get("party_name") or "",
                    "tenant_id": "",
                    "dimension_name": "Combined",
                    "buckets": dict(group_buckets),
                    "total": group_total,
                    "invoice_count": invoice_count,
                    "is_combined": True,
                    "is_highlighted": True,
                    "group_key": name_key,
                    "group_total": group_total,
                    "group_buckets": dict(group_buckets),
                    "within_group_index": len(group),
                    "sort_index": sort_index,
                }
            )
            sort_index += 1

    return grouped


def _add_aging_balance(
    *,
    party_map,
    bucket_totals,
    detail_rows,
    party,
    tenant_id,
    dimension_names,
    document_id,
    document_number,
    document_date,
    due_date,
    basis_date,
    as_of_date,
    net_amount,
    settled_amount,
    balance,
    document_kind="invoice",
):
    if balance == 0:
        return Decimal("0.00")

    days_overdue = max(0, (as_of_date - basis_date).days)
    bucket = _aging_bucket_for_days(days_overdue)
    party_row = _ensure_aging_party_row(
        party_map,
        party=party,
        tenant_id=tenant_id,
        dimension_names=dimension_names,
    )
    party_row["buckets"][bucket] = _money(party_row["buckets"][bucket] + balance)
    party_row["total"] = _money(party_row["total"] + balance)
    party_row["invoice_count"] += 1
    bucket_totals[bucket] = _money(bucket_totals[bucket] + balance)

    detail_rows.append(
        {
            "invoice_id": str(document_id),
            "document_number": document_number,
            "document_kind": document_kind,
            "party_id": party_row["party_id"],
            "party_name": party_row["party_name"],
            "tenant_id": tenant_id,
            "dimension_name": party_row["dimension_name"],
            "invoice_date": document_date.isoformat() if document_date else "",
            "due_date": due_date.isoformat() if due_date else "",
            "aging_basis_date": basis_date.isoformat(),
            "days_overdue": days_overdue,
            "bucket": bucket,
            "bucket_label": AGING_BUCKET_LABELS[bucket],
            "net_amount": str(_money(net_amount)),
            "settled_amount": str(_money(settled_amount)),
            "balance_amount": str(balance),
        }
    )
    return balance


def _party_oversettlement_group_key(party):
    """
    Group credits by trading-partner name (not Customer/Supplier row id).

    Opening balances and invoices for the same business often live on
    per-dimension party rows; party ledger already nets them by name.
    """
    name = getattr(party, "business_name", None) or getattr(party, "name", None) or ""
    normalized = _normalize_aging_party_name(name)
    if normalized:
        return normalized
    return f"id:{party.id}"


def _opening_balance_pending_rows(
    *,
    tenant_ids,
    as_of_date,
    party_type,
    party_attr,
    financials_fn,
    settled_key,
):
    """Build pending aging rows for party openings (raw_balance may be negative)."""
    from inventory.models import PartyOpeningBalance

    openings = (
        PartyOpeningBalance.objects.filter(
            tenant_id__in=tenant_ids,
            party_type=party_type,
            deleted_at__isnull=True,
            date__lte=as_of_date,
        )
        .select_related(party_attr)
        .order_by("date", "created_at")
    )

    pending = []
    for opening in openings:
        party = getattr(opening, party_attr, None)
        if party is None:
            continue

        financials = financials_fn(opening, as_of_date=as_of_date)
        net_amount = _money(
            financials.get("opening_amount", financials.get("net_amount", 0))
        )
        settled_amount = _money(financials.get(settled_key, 0))
        if "raw_balance" in financials:
            raw_balance = _money(financials["raw_balance"])
        else:
            raw_balance = _money(net_amount - settled_amount)

        pending.append(
            {
                "party": party,
                "tenant_id": opening.tenant_id,
                "document_id": opening.id,
                "document_number": _party_opening_document_number(opening),
                "document_date": opening.date,
                "due_date": None,
                "basis_date": opening.date,
                "net_amount": net_amount,
                "settled_amount": settled_amount,
                "raw_balance": raw_balance,
                "document_kind": "opening",
            }
        )
    return pending


def _apply_party_oversettlement_credits(pending_rows):
    """
    When receipts/returns/payments on one document exceed its net, the leftover
    credit still reduces the party control account (ledger) but would be lost if
    we clamp each document at zero. Reassign that excess to the same trading
    partner's other open documents (oldest first) so aging matches the ledger.

    Grouping is by normalized business name so AM/SAMS party clones of the same
    customer/supplier share surplus. Parties with no surplus are unchanged.
    """
    if not pending_rows:
        return []

    by_party = defaultdict(list)
    for row in pending_rows:
        by_party[_party_oversettlement_group_key(row["party"])].append(row)

    adjusted = []
    for rows in by_party.values():
        rows = sorted(
            rows,
            key=lambda item: (
                item["document_date"] or item["basis_date"],
                item["document_number"],
                item["tenant_id"],
            ),
        )
        excess = sum(
            (
                _money(max(-item["raw_balance"], Decimal("0.00")))
                for item in rows
            ),
            Decimal("0.00"),
        )
        for item in rows:
            balance = _money(max(item["raw_balance"], Decimal("0.00")))
            if excess > 0 and balance > 0:
                applied = min(balance, excess)
                balance = _money(balance - applied)
                excess = _money(excess - applied)
                item = {
                    **item,
                    "settled_amount": _money(item["settled_amount"] + applied),
                }
            if balance > 0:
                adjusted.append({**item, "balance": balance})
    return adjusted


def _build_invoice_aging_report(
    *,
    tenant_ids,
    as_of_date,
    invoice_queryset,
    party_attr,
    financials_fn,
    line_totals_fn,
    settled_keys,
    report_type,
    opening_party_type=None,
    opening_financials_fn=None,
    opening_settled_key=None,
    include_openings=True,
    unused_advance_fn=None,
):
    """
    Build AR/AP aging from unpaid invoice balances plus unpaid party opening balances.
    Invoice aging uses due_date when set, otherwise invoice date.
    Opening balances age from their opening date.
    Balances are computed as of as_of_date (later receipts/returns/payments ignored).
    Over-settlement on one document (invoice or opening) is reassigned to other open
    documents of the same trading partner (by business name, oldest first) so aging
    matches the party ledger. Parties with no surplus are left unchanged.
    """
    dimension_names = _dimension_name_map(tenant_ids)
    bucket_totals = _empty_aging_buckets()
    total_outstanding = Decimal("0.00")
    detail_rows = []
    party_map = {}
    pending_rows = []

    # Only documents that existed on/before the as-of date.
    invoice_queryset = invoice_queryset.filter(date__lte=as_of_date)

    for invoice in invoice_queryset.select_related(party_attr).prefetch_related("lines"):
        financials = financials_fn(invoice, as_of_date=as_of_date)
        line_totals = line_totals_fn(invoice, tenant_ids)
        if not line_totals:
            continue

        party = getattr(invoice, party_attr)
        basis_date = invoice.due_date or invoice.date
        for line_tenant_id, scoped_line_total in line_totals.items():
            net_amount = _allocated_invoice_amount(
                invoice,
                financials["net_amount"],
                scoped_line_total,
            )
            settled_amount = sum(
                _allocated_invoice_amount(invoice, financials.get(key, 0), scoped_line_total)
                for key in settled_keys
            )
            raw_balance = _money(net_amount - settled_amount)
            pending_rows.append(
                {
                    "party": party,
                    "tenant_id": line_tenant_id,
                    "document_id": invoice.id,
                    "document_number": invoice.invoice_number,
                    "document_date": invoice.date,
                    "due_date": invoice.due_date,
                    "basis_date": basis_date,
                    "net_amount": net_amount,
                    "settled_amount": settled_amount,
                    "raw_balance": raw_balance,
                    "document_kind": "invoice",
                }
            )

    if (
        include_openings
        and opening_party_type
        and opening_financials_fn
        and opening_settled_key
    ):
        pending_rows.extend(
            _opening_balance_pending_rows(
                tenant_ids=tenant_ids,
                as_of_date=as_of_date,
                party_type=opening_party_type,
                party_attr=party_attr,
                financials_fn=opening_financials_fn,
                settled_key=opening_settled_key,
            )
        )

    for item in _apply_party_oversettlement_credits(pending_rows):
        total_outstanding = _money(
            total_outstanding
            + _add_aging_balance(
                party_map=party_map,
                bucket_totals=bucket_totals,
                detail_rows=detail_rows,
                party=item["party"],
                tenant_id=item["tenant_id"],
                dimension_names=dimension_names,
                document_id=item["document_id"],
                document_number=item["document_number"],
                document_date=item["document_date"],
                due_date=item["due_date"],
                basis_date=item["basis_date"],
                as_of_date=as_of_date,
                net_amount=item["net_amount"],
                settled_amount=item["settled_amount"],
                balance=item["balance"],
                document_kind=item.get("document_kind", "invoice"),
            )
        )

    if unused_advance_fn:
        for credit in unused_advance_fn(tenant_ids, as_of_date):
            unused_amount = _money(credit.get("amount") or 0)
            if unused_amount <= 0 or not credit.get("party"):
                continue
            credit_date = credit.get("date") or as_of_date
            total_outstanding = _money(
                total_outstanding
                + _add_aging_balance(
                    party_map=party_map,
                    bucket_totals=bucket_totals,
                    detail_rows=detail_rows,
                    party=credit["party"],
                    tenant_id=credit.get("tenant_id"),
                    dimension_names=dimension_names,
                    document_id=credit.get("document_id"),
                    document_number="Advance",
                    document_date=credit_date,
                    due_date=None,
                    basis_date=credit_date,
                    as_of_date=as_of_date,
                    net_amount=Decimal("0.00"),
                    settled_amount=unused_amount,
                    balance=_money(-unused_amount),
                    document_kind="advance",
                )
            )

    party_rows = _group_aging_party_rows(list(party_map.values()))
    for row in party_rows:
        if isinstance(row.get("buckets"), dict) and row["buckets"]:
            sample = next(iter(row["buckets"].values()))
            if not isinstance(sample, str):
                row["buckets"] = {
                    key: str(row["buckets"][key]) for key in AGING_BUCKET_KEYS
                }
        if isinstance(row.get("group_buckets"), dict) and row["group_buckets"]:
            sample = next(iter(row["group_buckets"].values()))
            if not isinstance(sample, str):
                row["group_buckets"] = {
                    key: str(row["group_buckets"][key]) for key in AGING_BUCKET_KEYS
                }
        if not isinstance(row.get("total"), str):
            row["total"] = str(row["total"])
        if row.get("group_total") is not None and not isinstance(row["group_total"], str):
            row["group_total"] = str(row["group_total"])

    detail_rows.sort(
        key=lambda row: (
            (row["party_name"] or "").casefold(),
            row.get("dimension_name") or row.get("tenant_id") or "",
            -row["days_overdue"],
            row["document_number"],
        ),
    )

    return {
        "report_type": report_type,
        "as_of_date": as_of_date.isoformat(),
        "buckets": [
            {"key": key, "label": AGING_BUCKET_LABELS[key]} for key in AGING_BUCKET_KEYS
        ],
        "summary": {
            "total_outstanding": str(total_outstanding),
            "bucket_totals": {key: str(bucket_totals[key]) for key in AGING_BUCKET_KEYS},
            "party_count": len(
                [row for row in party_rows if not row.get("is_combined")]
            ),
            "invoice_count": len(detail_rows),
        },
        "party_rows": party_rows,
        "detail_rows": detail_rows,
    }


def build_receivable_aging_report(
    tenant_ids,
    as_of_date,
    salesman_id=None,
    salesman_ids=None,
):
    from inventory.models import PartyOpeningBalance
    from sales.advance import list_unused_customer_advances
    from sales.models import SalesInvoice
    from sales.services import (
        get_customer_opening_balance_financials,
        get_sales_invoice_financials,
    )

    queryset = (
        SalesInvoice.objects.filter(deleted_at__isnull=True)
        .filter(Q(tenant_id__in=tenant_ids) | Q(lines__tenant_id__in=tenant_ids))
        .distinct()
        .order_by("date", "invoice_number")
    )
    if salesman_id:
        queryset = queryset.filter(salesman_id=salesman_id)
    elif salesman_ids:
        queryset = queryset.filter(salesman_id__in=salesman_ids)

    # Opening balances are not tied to a salesman; exclude them when filtering.
    include_openings = not bool(salesman_id or salesman_ids)

    return _build_invoice_aging_report(
        tenant_ids=tenant_ids,
        as_of_date=as_of_date,
        invoice_queryset=queryset,
        party_attr="customer",
        financials_fn=get_sales_invoice_financials,
        line_totals_fn=_sales_invoice_line_totals,
        settled_keys=("returned_amount", "received_amount"),
        report_type="receivable",
        opening_party_type=PartyOpeningBalance.PartyType.CUSTOMER,
        opening_financials_fn=get_customer_opening_balance_financials,
        opening_settled_key="received_amount",
        include_openings=include_openings,
        unused_advance_fn=list_unused_customer_advances,
    )


def build_payable_aging_report(tenant_ids, as_of_date):
    from inventory.models import PartyOpeningBalance
    from purchase.advance import list_unused_supplier_advances
    from purchase.models import PurchaseInvoice
    from purchase.services import (
        get_purchase_invoice_financials,
        get_supplier_opening_balance_financials,
    )

    queryset = (
        PurchaseInvoice.objects.filter(deleted_at__isnull=True)
        .filter(Q(tenant_id__in=tenant_ids) | Q(lines__tenant_id__in=tenant_ids))
        .distinct()
        .order_by("date", "invoice_number")
    )

    return _build_invoice_aging_report(
        tenant_ids=tenant_ids,
        as_of_date=as_of_date,
        invoice_queryset=queryset,
        party_attr="supplier",
        financials_fn=get_purchase_invoice_financials,
        line_totals_fn=_purchase_invoice_line_totals,
        settled_keys=("returned_amount", "paid_amount"),
        report_type="payable",
        opening_party_type=PartyOpeningBalance.PartyType.SUPPLIER,
        opening_financials_fn=get_supplier_opening_balance_financials,
        opening_settled_key="paid_amount",
        unused_advance_fn=list_unused_supplier_advances,
    )


def build_sales_report(
    tenant_ids,
    from_date,
    to_date,
    customer_id=None,
    product_id=None,
    salesman_id=None,
    salesman_ids=None,
    warehouse_id=None,
):
    from sales.models import SalesBankReceiptLine, SalesInvoice, SalesInvoiceLine, SalesReturn
    from sales.services import get_sales_invoice_financials

    dimension_names = _dimension_name_map(tenant_ids)
    line_queryset = SalesInvoiceLine.objects.filter(
        deleted_at__isnull=True,
        tenant_id__in=tenant_ids,
    ).select_related("product", "product__unit")

    invoices = (
        SalesInvoice.objects.filter(
            deleted_at__isnull=True,
            date__gte=from_date,
            date__lte=to_date,
        )
        .filter(Q(tenant_id__in=tenant_ids) | Q(lines__tenant_id__in=tenant_ids))
        .distinct()
        .select_related("customer", "warehouse", "salesman", "sales_order")
        .prefetch_related(Prefetch("lines", queryset=line_queryset))
        .order_by("date", "invoice_number")
    )

    if customer_id:
        invoices = invoices.filter(customer_id=customer_id)
    if salesman_id:
        invoices = invoices.filter(salesman_id=salesman_id)
    elif salesman_ids:
        invoices = invoices.filter(salesman_id__in=salesman_ids)
    if warehouse_id:
        invoices = invoices.filter(warehouse_id=warehouse_id)
    if product_id:
        invoices = invoices.filter(lines__product_id=product_id, lines__deleted_at__isnull=True).distinct()

    invoice_rows = []
    product_rows_map = {}
    customer_rows_map = {}
    salesman_rows_map = {}
    warehouse_rows_map = {}
    dimension_rows_map = {}
    monthly_rows_map = defaultdict(
        lambda: {
            "invoice_count": 0,
            "quantity": Decimal("0.00"),
            "gross_amount": Decimal("0.00"),
            "line_discount": Decimal("0.00"),
            "line_net_sales": Decimal("0.00"),
            "invoice_discount": Decimal("0.00"),
            "invoice_net_sales": Decimal("0.00"),
            "returned_amount": Decimal("0.00"),
            "received_amount": Decimal("0.00"),
            "balance_amount": Decimal("0.00"),
            "cost_total": Decimal("0.00"),
            "profit": Decimal("0.00"),
        }
    )
    daily_rows_map = defaultdict(
        lambda: {
            "invoice_count": 0,
            "quantity": Decimal("0.00"),
            "gross_amount": Decimal("0.00"),
            "line_discount": Decimal("0.00"),
            "line_net_sales": Decimal("0.00"),
            "invoice_discount": Decimal("0.00"),
            "invoice_net_sales": Decimal("0.00"),
            "returned_amount": Decimal("0.00"),
            "received_amount": Decimal("0.00"),
            "balance_amount": Decimal("0.00"),
            "cost_total": Decimal("0.00"),
            "profit": Decimal("0.00"),
        }
    )

    summary = {
        "invoice_count": 0,
        "customer_count": set(),
        "product_count": set(),
        "quantity": Decimal("0.00"),
        "gross_amount": Decimal("0.00"),
        "line_discount": Decimal("0.00"),
        "line_net_sales": Decimal("0.00"),
        "invoice_discount": Decimal("0.00"),
        "invoice_net_sales": Decimal("0.00"),
        "returned_amount": Decimal("0.00"),
        "received_amount": Decimal("0.00"),
        "balance_amount": Decimal("0.00"),
        "cost_total": Decimal("0.00"),
        "profit": Decimal("0.00"),
        "salesman_commission": Decimal("0.00"),
    }

    def add_group_row(map_obj, key, base):
        if key not in map_obj:
            map_obj[key] = {
                **base,
                "invoice_count": 0,
                "quantity": Decimal("0.00"),
                "gross_amount": Decimal("0.00"),
                "line_discount": Decimal("0.00"),
                "line_net_sales": Decimal("0.00"),
                "invoice_net_sales": Decimal("0.00"),
                "returned_amount": Decimal("0.00"),
                "received_amount": Decimal("0.00"),
                "balance_amount": Decimal("0.00"),
                "cost_total": Decimal("0.00"),
                "profit": Decimal("0.00"),
            }
        return map_obj[key]

    def add_amounts(row, invoice, lines, financials):
        line_quantity = sum((line.quantity for line in lines), Decimal("0.00"))
        gross = sum((line.amount for line in lines), Decimal("0.00"))
        line_discount = sum((line.discount for line in lines), Decimal("0.00"))
        line_net = sum((line.total_amount for line in lines), Decimal("0.00"))
        cost_total = sum((line.cost_total for line in lines), Decimal("0.00"))
        profit = sum((line.profit for line in lines), Decimal("0.00"))
        invoice_net = (
            _money((invoice.net_amount * line_net) / invoice.gross_amount)
            if invoice.gross_amount
            else Decimal("0.00")
        )
        returned_amount = (
            _money((financials["returned_amount"] * line_net) / invoice.gross_amount)
            if invoice.gross_amount
            else Decimal("0.00")
        )
        received_amount = (
            _money((financials["received_amount"] * line_net) / invoice.gross_amount)
            if invoice.gross_amount
            else Decimal("0.00")
        )
        balance_amount = max(
            _money(invoice_net - returned_amount - received_amount),
            Decimal("0.00"),
        )

        row["invoice_count"] += 1
        row["quantity"] += line_quantity
        row["gross_amount"] += gross
        row["line_discount"] += line_discount
        row["line_net_sales"] += line_net
        row["invoice_net_sales"] += invoice_net
        row["returned_amount"] += returned_amount
        row["received_amount"] += received_amount
        row["balance_amount"] += balance_amount
        row["cost_total"] += cost_total
        row["profit"] += profit

        return {
            "quantity": line_quantity,
            "gross": gross,
            "line_discount": line_discount,
            "line_net": line_net,
            "cost_total": cost_total,
            "profit": profit,
            "invoice_net": invoice_net,
            "returned_amount": returned_amount,
            "received_amount": received_amount,
            "balance_amount": balance_amount,
        }

    invoices = list(invoices)
    invoice_ids = [invoice.id for invoice in invoices]
    return_rows = []
    receipt_rows = []

    for invoice in invoices:
        scoped_lines = [
            line
            for line in invoice.lines.all()
            if line.tenant_id in tenant_ids
            if not product_id or str(line.product_id) == str(product_id)
        ]
        if not scoped_lines:
            continue

        financials = get_sales_invoice_financials(invoice)
        line_totals = add_amounts(
            {
                "invoice_count": 0,
                "quantity": Decimal("0.00"),
                "gross_amount": Decimal("0.00"),
                "line_discount": Decimal("0.00"),
                "line_net_sales": Decimal("0.00"),
                "invoice_net_sales": Decimal("0.00"),
                "returned_amount": Decimal("0.00"),
                "received_amount": Decimal("0.00"),
                "balance_amount": Decimal("0.00"),
                "cost_total": Decimal("0.00"),
                "profit": Decimal("0.00"),
            },
            invoice,
            scoped_lines,
            financials,
        )

        summary["invoice_count"] += 1
        summary["customer_count"].add(str(invoice.customer_id))
        summary["quantity"] += line_totals["quantity"]
        summary["gross_amount"] += line_totals["gross"]
        summary["line_discount"] += line_totals["line_discount"]
        summary["line_net_sales"] += line_totals["line_net"]
        summary["invoice_discount"] += invoice.invoice_discount
        summary["invoice_net_sales"] += line_totals["invoice_net"]
        summary["returned_amount"] += line_totals["returned_amount"]
        summary["received_amount"] += line_totals["received_amount"]
        summary["balance_amount"] += line_totals["balance_amount"]
        summary["cost_total"] += line_totals["cost_total"]
        summary["profit"] += line_totals["profit"]
        summary["salesman_commission"] += invoice.salesman_commission_amount

        for line in scoped_lines:
            summary["product_count"].add(str(line.product_id))
            product = line.product
            row = add_group_row(
                product_rows_map,
                str(product.id),
                {
                    "product_id": str(product.id),
                    "sku": product.sku,
                    "product_name": product.name,
                    "unit": product.unit.name if product.unit else "",
                },
            )
            row["invoice_count"] += 1
            row["quantity"] += line.quantity
            row["gross_amount"] += line.amount
            row["line_discount"] += line.discount
            row["line_net_sales"] += line.total_amount
            row["invoice_net_sales"] += (
                _money((invoice.net_amount * line.total_amount) / invoice.gross_amount)
                if invoice.gross_amount
                else Decimal("0.00")
            )
            row["cost_total"] += line.cost_total
            row["profit"] += line.profit

        customer = invoice.customer
        customer_row = add_group_row(
            customer_rows_map,
            str(customer.id),
            {"customer_id": str(customer.id), "customer_name": customer.business_name or customer.name},
        )
        add_amounts(customer_row, invoice, scoped_lines, financials)

        salesman_key = str(invoice.salesman_id) if invoice.salesman_id else "none"
        salesman_row = add_group_row(
            salesman_rows_map,
            salesman_key,
            {
                "salesman_id": str(invoice.salesman_id) if invoice.salesman_id else "",
                "salesman_code": invoice.salesman.code if invoice.salesman else "",
                "salesman_name": invoice.salesman.name if invoice.salesman else "No salesman",
            },
        )
        add_amounts(salesman_row, invoice, scoped_lines, financials)

        warehouse = invoice.warehouse
        warehouse_row = add_group_row(
            warehouse_rows_map,
            str(warehouse.id),
            {"warehouse_id": str(warehouse.id), "warehouse_name": warehouse.name},
        )
        add_amounts(warehouse_row, invoice, scoped_lines, financials)

        for dimension_tenant_id in sorted({line.tenant_id for line in scoped_lines}):
            dimension_lines = [line for line in scoped_lines if line.tenant_id == dimension_tenant_id]
            dimension_row = add_group_row(
                dimension_rows_map,
                dimension_tenant_id,
                {
                    "tenant_id": dimension_tenant_id,
                    "dimension_name": dimension_names.get(dimension_tenant_id, dimension_tenant_id),
                },
            )
            add_amounts(dimension_row, invoice, dimension_lines, financials)

        month_key = invoice.date.replace(day=1).isoformat()
        month_row = monthly_rows_map[month_key]
        add_amounts(month_row, invoice, scoped_lines, financials)

        day_key = invoice.date.isoformat()
        day_row = daily_rows_map[day_key]
        add_amounts(day_row, invoice, scoped_lines, financials)

        margin = (line_totals["profit"] / line_totals["line_net"] * Decimal("100")) if line_totals["line_net"] else Decimal("0.00")
        invoice_rows.append(
            {
                "invoice_id": str(invoice.id),
                "invoice_number": invoice.invoice_number,
                "order_reference": invoice.order_reference,
                "date": invoice.date.isoformat(),
                "due_date": invoice.due_date.isoformat() if invoice.due_date else "",
                "tenant_id": invoice.tenant_id,
                "dimension_name": dimension_names.get(invoice.tenant_id, invoice.tenant_id),
                "customer_id": str(invoice.customer_id),
                "customer_name": customer.business_name or customer.name,
                "warehouse_id": str(warehouse.id) if warehouse else "",
                "warehouse_name": warehouse.name if warehouse else "",
                "salesman_id": str(invoice.salesman_id) if invoice.salesman_id else "",
                "salesman_name": invoice.salesman.name if invoice.salesman else "",
                "line_count": len(scoped_lines),
                "quantity": str(_money(line_totals["quantity"])),
                "gross_amount": str(_money(line_totals["gross"])),
                "line_discount": str(_money(line_totals["line_discount"])),
                "line_net_sales": str(_money(line_totals["line_net"])),
                "invoice_discount": str(_money(invoice.invoice_discount)),
                "invoice_net_sales": str(_money(line_totals["invoice_net"])),
                "returned_amount": str(_money(line_totals["returned_amount"])),
                "received_amount": str(_money(line_totals["received_amount"])),
                "balance_amount": str(_money(line_totals["balance_amount"])),
                "cost_total": str(_money(line_totals["cost_total"])),
                "profit": str(_money(line_totals["profit"])),
                "margin_percent": str(_money(margin)),
                "salesman_commission": str(_money(invoice.salesman_commission_amount)),
            }
        )

    if invoice_ids:
        returns = (
            SalesReturn.objects.filter(
                tenant_id__in=tenant_ids,
                sales_invoice_id__in=invoice_ids,
                deleted_at__isnull=True,
            )
            .select_related("customer", "sales_invoice")
            .order_by("date", "return_number")
        )
        receipts = (
            SalesBankReceiptLine.objects.filter(
                Q(tenant_id__in=tenant_ids) | Q(receipt__tenant_id__in=tenant_ids),
                sales_invoice_id__in=invoice_ids,
                deleted_at__isnull=True,
                receipt__deleted_at__isnull=True,
            )
            .select_related(
                "customer",
                "sales_invoice",
                "salesman",
                "receipt",
                "bank_account",
            )
            .order_by("receipt__date", "receipt__receipt_number", "created_at")
        )
        for item in returns:
            return_rows.append(
                {
                    "return_id": str(item.id),
                    "return_number": item.return_number,
                    "date": item.date.isoformat(),
                    "invoice_id": str(item.sales_invoice_id) if item.sales_invoice_id else "",
                    "invoice_number": item.sales_invoice.invoice_number,
                    "customer_id": str(item.customer_id) if item.customer_id else "",
                    "customer_name": item.customer.business_name or item.customer.name,
                    "amount": str(_money(item.gross_amount)),
                    "remarks": item.remarks,
                }
            )
        for item in receipts:
            receipt_rows.append(
                {
                    "receipt_id": str(item.receipt_id),
                    "receipt_number": item.receipt.receipt_number,
                    "date": item.receipt.date.isoformat(),
                    "invoice_id": str(item.sales_invoice_id) if item.sales_invoice_id else "",
                    "invoice_number": item.sales_invoice.invoice_number,
                    "customer_id": str(item.customer_id) if item.customer_id else "",
                    "customer_name": item.customer.business_name or item.customer.name,
                    "tenant_id": item.tenant_id or item.receipt.tenant_id,
                    "dimension_name": dimension_names.get(
                        item.tenant_id or item.receipt.tenant_id,
                        item.tenant_id or item.receipt.tenant_id,
                    ),
                    "salesman_id": str(item.salesman_id) if item.salesman_id else "",
                    "salesman_name": item.salesman.name if item.salesman else "",
                    "bank_account": (
                        item.bank_account.name if item.bank_account else ""
                    ),
                    "amount": str(_money(item.amount)),
                    "recovery_commission_rate": str(_money(item.recovery_commission_rate)),
                    "recovery_commission_amount": str(_money(item.recovery_commission_amount)),
                    "remarks": item.receipt.remarks,
                }
            )

    def serialize_group_rows(rows, sort_key="line_net_sales"):
        serialized = []
        for row in rows:
            margin = (row["profit"] / row["line_net_sales"] * Decimal("100")) if row["line_net_sales"] else Decimal("0.00")
            serialized.append(
                {
                    **{
                        key: value
                        for key, value in row.items()
                        if key
                        not in {
                            "quantity",
                            "gross_amount",
                            "line_discount",
                            "line_net_sales",
                            "invoice_net_sales",
                            "returned_amount",
                            "received_amount",
                            "balance_amount",
                            "cost_total",
                            "profit",
                        }
                    },
                    "quantity": str(_money(row["quantity"])),
                    "gross_amount": str(_money(row["gross_amount"])),
                    "line_discount": str(_money(row["line_discount"])),
                    "line_net_sales": str(_money(row["line_net_sales"])),
                    "invoice_net_sales": str(_money(row["invoice_net_sales"])),
                    "returned_amount": str(_money(row["returned_amount"])),
                    "received_amount": str(_money(row["received_amount"])),
                    "balance_amount": str(_money(row["balance_amount"])),
                    "cost_total": str(_money(row["cost_total"])),
                    "profit": str(_money(row["profit"])),
                    "margin_percent": str(_money(margin)),
                }
            )
        if not sort_key:
            return serialized
        return sorted(serialized, key=lambda item: Decimal(item.get(sort_key) or "0"), reverse=True)

    net_after_returns = summary["invoice_net_sales"] - summary["returned_amount"]
    margin = (summary["profit"] / summary["line_net_sales"] * Decimal("100")) if summary["line_net_sales"] else Decimal("0.00")

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "filters": {
            "customer_id": str(customer_id or ""),
            "product_id": str(product_id or ""),
            "salesman_id": str(salesman_id or ""),
            "warehouse_id": str(warehouse_id or ""),
        },
        "summary": {
            "invoice_count": summary["invoice_count"],
            "customer_count": len(summary["customer_count"]),
            "product_count": len(summary["product_count"]),
            "return_count": len(return_rows),
            "receipt_count": len(receipt_rows),
            "quantity": str(_money(summary["quantity"])),
            "gross_amount": str(_money(summary["gross_amount"])),
            "line_discount": str(_money(summary["line_discount"])),
            "line_net_sales": str(_money(summary["line_net_sales"])),
            "invoice_discount": str(_money(summary["invoice_discount"])),
            "invoice_net_sales": str(_money(summary["invoice_net_sales"])),
            "returned_amount": str(_money(summary["returned_amount"])),
            "net_after_returns": str(_money(net_after_returns)),
            "received_amount": str(_money(summary["received_amount"])),
            "balance_amount": str(_money(summary["balance_amount"])),
            "cost_total": str(_money(summary["cost_total"])),
            "profit": str(_money(summary["profit"])),
            "margin_percent": str(_money(margin)),
            "salesman_commission": str(_money(summary["salesman_commission"])),
        },
        "invoice_rows": invoice_rows,
        "product_rows": serialize_group_rows(product_rows_map.values()),
        "customer_rows": serialize_group_rows(customer_rows_map.values()),
        "salesman_rows": serialize_group_rows(salesman_rows_map.values()),
        "warehouse_rows": serialize_group_rows(warehouse_rows_map.values()),
        "dimension_rows": serialize_group_rows(dimension_rows_map.values()),
        "monthly_rows": serialize_group_rows(
            [
                {"month": month, **values}
                for month, values in sorted(monthly_rows_map.items())
            ],
            sort_key=None,
        ),
        "daily_rows": serialize_group_rows(
            [
                {"date": day, **values}
                for day, values in sorted(daily_rows_map.items())
            ],
            sort_key=None,
        ),
        "return_rows": return_rows,
        "receipt_rows": receipt_rows,
    }


def build_salesman_performance_report(
    tenant_ids,
    from_date,
    to_date,
    salesman_id=None,
    salesman_ids=None,
):
    """
    Salesman performance for a date range:
    - Sales commission from invoices dated in the period (with a salesman assigned).
    - Recovery commission from bank receipts dated in the period on invoiced sales
      and opening-balance collections (when a salesman is assigned on the receipt line).

    Invoice amounts are allocated to dimensions from invoice line tenant_id (product
    dimension). Opening-balance receipts use the receipt line tenant_id.
    """
    from sales.models import SalesBankReceiptLine, SalesInvoice, SalesInvoiceLine
    from sales.services import get_sales_invoice_financials

    dimension_names = _dimension_name_map(tenant_ids)
    all_lines_queryset = SalesInvoiceLine.objects.filter(deleted_at__isnull=True)

    invoices = (
        SalesInvoice.objects.filter(
            deleted_at__isnull=True,
            salesman_id__isnull=False,
            date__gte=from_date,
            date__lte=to_date,
        )
        .filter(Q(tenant_id__in=tenant_ids) | Q(lines__tenant_id__in=tenant_ids))
        .distinct()
        .select_related("salesman", "customer")
        .prefetch_related(Prefetch("lines", queryset=all_lines_queryset))
        .order_by("date", "invoice_number")
    )
    if salesman_id:
        invoices = invoices.filter(salesman_id=salesman_id)
    elif salesman_ids:
        invoices = invoices.filter(salesman_id__in=salesman_ids)

    invoice_receipt_lines = (
        SalesBankReceiptLine.objects.filter(
            deleted_at__isnull=True,
            receipt__deleted_at__isnull=True,
            receipt__date__gte=from_date,
            receipt__date__lte=to_date,
            sales_invoice__isnull=False,
            sales_invoice__deleted_at__isnull=True,
            receipt_against=SalesBankReceiptLine.ReceiptAgainst.INVOICE,
        )
        .filter(
            Q(sales_invoice__tenant_id__in=tenant_ids)
            | Q(
                sales_invoice__lines__tenant_id__in=tenant_ids,
                sales_invoice__lines__deleted_at__isnull=True,
            )
        )
        .filter(Q(salesman_id__isnull=False) | Q(sales_invoice__salesman_id__isnull=False))
        .select_related(
            "salesman",
            "customer",
            "sales_invoice",
            "sales_invoice__salesman",
            "receipt",
        )
        .prefetch_related(
            Prefetch("sales_invoice__lines", queryset=all_lines_queryset),
        )
        .distinct()
        .order_by("receipt__date", "receipt__receipt_number", "created_at")
    )
    if salesman_id:
        invoice_receipt_lines = invoice_receipt_lines.filter(
            Q(salesman_id=salesman_id)
            | Q(salesman_id__isnull=True, sales_invoice__salesman_id=salesman_id)
        )
    elif salesman_ids:
        invoice_receipt_lines = invoice_receipt_lines.filter(
            Q(salesman_id__in=salesman_ids)
            | Q(salesman_id__isnull=True, sales_invoice__salesman_id__in=salesman_ids)
        )

    opening_receipt_lines = (
        SalesBankReceiptLine.objects.filter(
            deleted_at__isnull=True,
            receipt__deleted_at__isnull=True,
            receipt__date__gte=from_date,
            receipt__date__lte=to_date,
            salesman_id__isnull=False,
            receipt_against=SalesBankReceiptLine.ReceiptAgainst.OPENING_BALANCE,
            party_opening_balance__isnull=False,
        )
        .filter(Q(tenant_id__in=tenant_ids) | Q(receipt__tenant_id__in=tenant_ids))
        .select_related(
            "salesman",
            "customer",
            "receipt",
            "party_opening_balance",
        )
        .distinct()
        .order_by("receipt__date", "receipt__receipt_number", "created_at")
    )
    if salesman_id:
        opening_receipt_lines = opening_receipt_lines.filter(salesman_id=salesman_id)
    elif salesman_ids:
        opening_receipt_lines = opening_receipt_lines.filter(salesman_id__in=salesman_ids)

    def _ensure_salesman_row(salesman, tenant_id):
        key = (tenant_id, str(salesman.id))
        if key not in salesman_map:
            salesman_map[key] = {
                "salesman_id": str(salesman.id),
                "code": salesman.code,
                "name": salesman.name,
                "tenant_id": tenant_id,
                "dimension_name": dimension_names.get(tenant_id, tenant_id),
                "commission_on_sales": str(_money(salesman.commission_on_sales)),
                "commission_on_recovery": str(_money(salesman.commission_on_recovery)),
                "invoice_count": 0,
                "receipt_count": 0,
                "net_sales": Decimal("0.00"),
                "sales_commission": Decimal("0.00"),
                "collected_amount": Decimal("0.00"),
                "recovery_commission": Decimal("0.00"),
                "total_commission": Decimal("0.00"),
            }
        return salesman_map[key]

    salesman_map = {}
    invoice_detail_rows = []
    receipt_detail_rows = []
    counted_invoice_ids = set()
    counted_receipt_ids = set()

    total_net_sales = Decimal("0.00")
    total_sales_commission = Decimal("0.00")
    total_collected = Decimal("0.00")
    total_recovery_commission = Decimal("0.00")

    for invoice in invoices:
        salesman = invoice.salesman
        dimension_totals = _sales_invoice_line_totals(invoice, tenant_ids)
        if not dimension_totals:
            continue

        financials = get_sales_invoice_financials(invoice)
        counted_invoice_ids.add(invoice.id)

        for dimension_tenant_id, line_total in dimension_totals.items():
            row = _ensure_salesman_row(salesman, dimension_tenant_id)
            net_amount = _allocated_invoice_amount(invoice, invoice.net_amount, line_total)
            sales_commission = _allocated_invoice_amount(
                invoice,
                invoice.salesman_commission_amount,
                line_total,
            )
            received_amount = _allocated_invoice_amount(
                invoice,
                financials["received_amount"],
                line_total,
            )
            balance_amount = _allocated_invoice_amount(
                invoice,
                financials["balance_amount"],
                line_total,
            )

            row["invoice_count"] += 1
            row["net_sales"] = _money(row["net_sales"] + net_amount)
            row["sales_commission"] = _money(row["sales_commission"] + sales_commission)

            total_net_sales = _money(total_net_sales + net_amount)
            total_sales_commission = _money(total_sales_commission + sales_commission)

            invoice_detail_rows.append(
                {
                    "invoice_id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.date.isoformat(),
                    "due_date": invoice.due_date.isoformat() if invoice.due_date else "",
                    "salesman_id": str(salesman.id),
                    "salesman_code": salesman.code,
                    "salesman_name": salesman.name,
                    "customer_id": str(invoice.customer_id) if invoice.customer_id else "",
                    "customer_name": invoice.customer.business_name or invoice.customer.name or "",
                    "tenant_id": dimension_tenant_id,
                    "dimension_name": row["dimension_name"],
                    "net_amount": str(net_amount),
                    "sales_commission_rate": str(_money(invoice.salesman_commission_rate)),
                    "sales_commission_amount": str(sales_commission),
                    "received_amount": str(received_amount),
                    "balance_amount": str(balance_amount),
                }
            )

    for receipt_line in invoice_receipt_lines:
        invoice = receipt_line.sales_invoice
        salesman = receipt_line.salesman or invoice.salesman
        if not salesman:
            continue

        dimension_totals = _sales_invoice_line_totals(invoice, tenant_ids)
        if not dimension_totals:
            continue

        counted_receipt_ids.add(receipt_line.receipt_id)

        for dimension_tenant_id, line_total in dimension_totals.items():
            row = _ensure_salesman_row(salesman, dimension_tenant_id)
            receipt_amount = _allocated_invoice_amount(invoice, receipt_line.amount, line_total)
            if receipt_line.salesman_id:
                recovery_rate = _money(receipt_line.recovery_commission_rate)
                recovery_commission = _allocated_invoice_amount(
                    invoice,
                    receipt_line.recovery_commission_amount,
                    line_total,
                )
            else:
                recovery_rate = _money(salesman.commission_on_recovery)
                recovery_commission = (
                    _money((receipt_amount * recovery_rate) / Decimal("100"))
                    if recovery_rate > 0
                    else Decimal("0.00")
                )

            row["receipt_count"] += 1
            row["collected_amount"] = _money(row["collected_amount"] + receipt_amount)
            row["recovery_commission"] = _money(row["recovery_commission"] + recovery_commission)

            total_collected = _money(total_collected + receipt_amount)
            total_recovery_commission = _money(total_recovery_commission + recovery_commission)

            receipt_detail_rows.append(
                {
                    "receipt_id": str(receipt_line.receipt_id),
                    "receipt_number": receipt_line.receipt.receipt_number,
                    "receipt_date": receipt_line.receipt.date.isoformat(),
                    "invoice_id": str(invoice.id),
                    "invoice_number": invoice.invoice_number,
                    "invoice_date": invoice.date.isoformat(),
                    "salesman_id": str(salesman.id),
                    "salesman_code": salesman.code,
                    "salesman_name": salesman.name,
                    "customer_id": str(receipt_line.customer_id) if receipt_line.customer_id else "",
                    "customer_name": (
                        receipt_line.customer.business_name or receipt_line.customer.name or ""
                    ),
                    "tenant_id": dimension_tenant_id,
                    "dimension_name": row["dimension_name"],
                    "receipt_amount": str(receipt_amount),
                    "recovery_commission_rate": str(recovery_rate),
                    "recovery_commission_amount": str(recovery_commission),
                }
            )

    for receipt_line in opening_receipt_lines:
        salesman = receipt_line.salesman
        if not salesman:
            continue

        dimension_tenant_id = (
            receipt_line.tenant_id
            or getattr(receipt_line.party_opening_balance, "tenant_id", None)
            or receipt_line.receipt.tenant_id
        )
        if dimension_tenant_id not in tenant_ids:
            continue

        counted_receipt_ids.add(receipt_line.receipt_id)
        row = _ensure_salesman_row(salesman, dimension_tenant_id)
        receipt_amount = _money(receipt_line.amount)
        recovery_rate = _money(receipt_line.recovery_commission_rate)
        recovery_commission = _money(receipt_line.recovery_commission_amount)
        if recovery_commission <= 0 and recovery_rate > 0:
            recovery_commission = _money((receipt_amount * recovery_rate) / Decimal("100"))

        row["receipt_count"] += 1
        row["collected_amount"] = _money(row["collected_amount"] + receipt_amount)
        row["recovery_commission"] = _money(row["recovery_commission"] + recovery_commission)

        total_collected = _money(total_collected + receipt_amount)
        total_recovery_commission = _money(total_recovery_commission + recovery_commission)

        receipt_detail_rows.append(
            {
                "receipt_id": str(receipt_line.receipt_id),
                "receipt_number": receipt_line.receipt.receipt_number,
                "receipt_date": receipt_line.receipt.date.isoformat(),
                "invoice_id": "",
                "invoice_number": "Opening Balance",
                "invoice_date": "",
                "salesman_id": str(salesman.id),
                "salesman_code": salesman.code,
                "salesman_name": salesman.name,
                "customer_id": str(receipt_line.customer_id) if receipt_line.customer_id else "",
                "customer_name": (
                    receipt_line.customer.business_name or receipt_line.customer.name or ""
                ),
                "tenant_id": dimension_tenant_id,
                "dimension_name": row["dimension_name"],
                "receipt_amount": str(receipt_amount),
                "recovery_commission_rate": str(recovery_rate),
                "recovery_commission_amount": str(recovery_commission),
            }
        )

    salesman_rows = []
    for row in salesman_map.values():
        row["total_commission"] = _money(row["sales_commission"] + row["recovery_commission"])
        salesman_rows.append(
            {
                **row,
                "net_sales": str(row["net_sales"]),
                "sales_commission": str(row["sales_commission"]),
                "collected_amount": str(row["collected_amount"]),
                "recovery_commission": str(row["recovery_commission"]),
                "total_commission": str(row["total_commission"]),
            }
        )

    salesman_rows.sort(
        key=lambda row: (Decimal(row["total_commission"]), row["name"]),
        reverse=True,
    )

    total_commission = _money(total_sales_commission + total_recovery_commission)

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "salesman_id": str(salesman_id) if salesman_id else "",
        "summary": {
            "salesman_count": len(salesman_rows),
            "invoice_count": len(counted_invoice_ids),
            "receipt_count": len(counted_receipt_ids),
            "total_net_sales": str(total_net_sales),
            "total_sales_commission": str(total_sales_commission),
            "total_collected": str(total_collected),
            "total_recovery_commission": str(total_recovery_commission),
            "total_commission": str(total_commission),
        },
        "salesman_rows": salesman_rows,
        "invoice_rows": invoice_detail_rows,
        "receipt_rows": receipt_detail_rows,
    }


def _journal_line_totals_for_accounts(tenant_ids, account_ids, *, as_of_date=None, from_date=None, to_date=None):
    """Sum journal activity per account.

    Balances are attributed to the account's COA row (account_id), not the
    journal line's tenant_id. Cross-dimension postings often set line.tenant_id
    to the source document dimension while the account belongs to another;
    filtering by line tenant_id drops those amounts and makes the balance sheet
    appear out of balance.
    """
    queryset = JournalLine.objects.filter(
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        account_id__in=account_ids,
        account__tenant_id__in=tenant_ids,
    )
    if as_of_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=as_of_date)
    if from_date is not None:
        queryset = queryset.filter(journal_entry__date__gte=from_date)
    if to_date is not None:
        queryset = queryset.filter(journal_entry__date__lte=to_date)

    return {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in queryset.values("account_id").annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }


def _trial_balance_columns(account, balance):
    """Map signed balance to debit/credit presentation columns."""
    balance = _money(balance)
    if balance == 0:
        return Decimal("0.00"), Decimal("0.00")
    if account.account_nature == Account.AccountNature.DEBIT:
        if balance > 0:
            return balance, Decimal("0.00")
        return Decimal("0.00"), abs(balance)
    if balance > 0:
        return Decimal("0.00"), balance
    return abs(balance), Decimal("0.00")


def build_trial_balance_report(tenant_ids, as_of_date):
    dimension_names = _dimension_name_map(tenant_ids)
    accounts = _accounts_for_balance_reports(tenant_ids, as_of_date)
    account_ids = [account.id for account in accounts]
    line_totals = _journal_line_totals_for_accounts(
        tenant_ids,
        account_ids,
        as_of_date=as_of_date,
    )
    journal_integrity = _raw_journal_totals(tenant_ids, as_of_date=as_of_date)

    rows = []
    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")

    for account in accounts:
        totals = line_totals.get(
            account.id,
            {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
        )
        balance = _balance_for_account(account, totals["debit"], totals["credit"])
        debit_balance, credit_balance = _trial_balance_columns(account, balance)
        if debit_balance == 0 and credit_balance == 0:
            continue

        total_debit += debit_balance
        total_credit += credit_balance
        rows.append(
            {
                "account_id": str(account.id),
                "code": account.code,
                "name": account.name,
                "account_group": account.account_group,
                "tenant_id": account.tenant_id,
                "dimension_name": dimension_names.get(account.tenant_id, account.tenant_id),
                "is_postable": account.is_postable,
                "is_active": account.is_active,
                "debit_balance": str(debit_balance),
                "credit_balance": str(credit_balance),
            }
        )

    total_debit = _money(total_debit)
    total_credit = _money(total_credit)
    difference = _money(total_debit - total_credit)

    return {
        "as_of_date": as_of_date.isoformat(),
        "rows": rows,
        "summary": {
            "account_count": len(rows),
            "total_debit": str(total_debit),
            "total_credit": str(total_credit),
            "difference": str(difference),
            "is_balanced": difference == 0,
            "journal_integrity": {
                "total_debit": str(journal_integrity["total_debit"]),
                "total_credit": str(journal_integrity["total_credit"]),
                "difference": str(journal_integrity["difference"]),
                "is_balanced": journal_integrity["difference"] == Decimal("0.00"),
            },
        },
    }


def build_general_ledger_report(tenant_ids, from_date, to_date):
    dimension_names = _dimension_name_map(tenant_ids)
    show_tenant = len(tenant_ids) > 1
    accounts = list(
        Account.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            is_active=True,
            is_postable=True,
        ).order_by("code", "tenant_id", "name")
    )
    account_ids = [account.id for account in accounts]

    opening_totals = {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__lt=from_date,
            account_id__in=account_ids,
        )
        .values("account_id")
        .annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }

    period_lines = (
        JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__gte=from_date,
            journal_entry__date__lte=to_date,
            account_id__in=account_ids,
        )
        .select_related("journal_entry", "account")
        .order_by("account__code", "journal_entry__date", "journal_entry__reference", "created_at")
    )

    lines_by_account = defaultdict(list)
    for line in period_lines:
        lines_by_account[line.account_id].append(line)

    account_sections = []
    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")

    for account in accounts:
        account_lines = lines_by_account.get(account.id, [])
        opening_totals_row = opening_totals.get(
            account.id,
            {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
        )
        opening_balance = _balance_for_account(
            account,
            opening_totals_row["debit"],
            opening_totals_row["credit"],
        )

        if opening_balance == 0 and not account_lines:
            continue

        section_rows = []
        if opening_balance != 0:
            bf_debit, bf_credit = _trial_balance_columns(account, opening_balance)
            section_rows.append(
                {
                    "id": "BF-OPENING",
                    "date": from_date.isoformat(),
                    "reference": "",
                    "document_type": "Opening Balance",
                    "remarks": "Brought forward",
                    "debit": str(bf_debit),
                    "credit": str(bf_credit),
                    "tenant_id": account.tenant_id if show_tenant else "",
                }
            )

        running_debit = sum((Decimal(row["debit"]) for row in section_rows), Decimal("0.00"))
        running_credit = sum((Decimal(row["credit"]) for row in section_rows), Decimal("0.00"))

        for line in account_lines:
            entry = line.journal_entry
            row = {
                "id": entry.reference,
                "date": entry.date.isoformat(),
                "reference": entry.reference,
                "document_type": entry.document_type,
                "remarks": line.line_description or entry.description or "",
                "debit": str(_money(line.debit)),
                "credit": str(_money(line.credit)),
                "source_type": entry.source_type or "",
                "source_id": str(entry.source_id) if entry.source_id else "",
            }
            if show_tenant:
                row["tenant_id"] = entry.tenant_id
            section_rows.append(row)
            running_debit += _money(line.debit)
            running_credit += _money(line.credit)

        total_debit += running_debit
        total_credit += running_credit

        account_sections.append(
            {
                "account_id": str(account.id),
                "code": account.code,
                "name": account.name,
                "tenant_id": account.tenant_id,
                "dimension_name": dimension_names.get(account.tenant_id, account.tenant_id),
                "opening_balance": str(opening_balance),
                "rows": section_rows,
                "total_debit": str(_money(running_debit)),
                "total_credit": str(_money(running_credit)),
            }
        )

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "account_sections": account_sections,
        "summary": {
            "account_count": len(account_sections),
            "total_debit": str(_money(total_debit)),
            "total_credit": str(_money(total_credit)),
        },
    }


def build_day_book_report(tenant_ids, from_date, to_date):
    dimension_names = _dimension_name_map(tenant_ids)
    show_tenant = len(tenant_ids) > 1

    entries = (
        JournalEntry.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            date__gte=from_date,
            date__lte=to_date,
        )
        .prefetch_related(
            Prefetch(
                "lines",
                queryset=JournalLine.objects.filter(deleted_at__isnull=True).select_related(
                    "account"
                ),
            )
        )
        .order_by("date", "reference", "created_at")
    )

    entry_rows = []
    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")

    for entry in entries:
        lines = []
        entry_debit = Decimal("0.00")
        entry_credit = Decimal("0.00")
        for line in entry.lines.all():
            entry_debit += _money(line.debit)
            entry_credit += _money(line.credit)
            lines.append(
                {
                    "account_code": line.account.code,
                    "account_name": line.account.name,
                    "debit": str(_money(line.debit)),
                    "credit": str(_money(line.credit)),
                    "line_description": line.line_description or "",
                }
            )

        total_debit += entry_debit
        total_credit += entry_credit
        entry_rows.append(
            {
                "entry_id": str(entry.id),
                "date": entry.date.isoformat(),
                "reference": entry.reference,
                "document_type": entry.document_type,
                "description": entry.description or "",
                "source_type": entry.source_type,
                "source_id": str(entry.source_id) if entry.source_id else "",
                "tenant_id": entry.tenant_id,
                "dimension_name": dimension_names.get(entry.tenant_id, entry.tenant_id),
                "total_debit": str(_money(entry_debit)),
                "total_credit": str(_money(entry_credit)),
                "lines": lines,
            }
        )

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "entry_rows": entry_rows,
        "summary": {
            "entry_count": len(entry_rows),
            "total_debit": str(_money(total_debit)),
            "total_credit": str(_money(total_credit)),
            "is_balanced": _money(total_debit) == _money(total_credit),
            "show_tenant": show_tenant,
        },
    }


def build_cash_flow_summary_report(tenant_ids, from_date, to_date):
    dimension_names = _dimension_name_map(tenant_ids)
    cash_accounts = list(
        Account.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            is_active=True,
            is_postable=True,
            account_type__in=[Account.AccountType.BANK, Account.AccountType.CASH],
        ).order_by("code", "tenant_id", "name")
    )
    account_ids = [account.id for account in cash_accounts]

    opening_totals = {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__lt=from_date,
            account_id__in=account_ids,
        )
        .values("account_id")
        .annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }

    period_lines = (
        JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__gte=from_date,
            journal_entry__date__lte=to_date,
            account_id__in=account_ids,
        )
        .select_related("journal_entry", "account")
        .order_by("journal_entry__date", "journal_entry__reference", "created_at")
    )

    opening_balance = Decimal("0.00")
    total_inflow = Decimal("0.00")
    total_outflow = Decimal("0.00")
    account_summaries = []
    movement_rows = []

    for account in cash_accounts:
        opening_row = opening_totals.get(
            account.id,
            {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
        )
        account_opening = _balance_for_account(
            account,
            opening_row["debit"],
            opening_row["credit"],
        )
        account_inflow = Decimal("0.00")
        account_outflow = Decimal("0.00")

        for line in period_lines:
            if line.account_id != account.id:
                continue
            entry = line.journal_entry
            debit = _money(line.debit)
            credit = _money(line.credit)
            account_inflow += debit
            account_outflow += credit
            movement_rows.append(
                {
                    "date": entry.date.isoformat(),
                    "reference": entry.reference,
                    "document_type": entry.document_type,
                    "source_type": entry.source_type or "",
                    "source_id": str(entry.source_id) if entry.source_id else "",
                    "account_id": str(account.id),
                    "account_code": account.code,
                    "account_name": account.name,
                    "tenant_id": account.tenant_id,
                    "dimension_name": dimension_names.get(account.tenant_id, account.tenant_id),
                    "description": line.line_description or entry.description or "",
                    "inflow": str(debit),
                    "outflow": str(credit),
                    "net": str(_money(debit - credit)),
                }
            )

        account_closing = _money(account_opening + account_inflow - account_outflow)
        opening_balance += account_opening
        total_inflow += account_inflow
        total_outflow += account_outflow
        account_summaries.append(
            {
                "account_id": str(account.id),
                "code": account.code,
                "name": account.name,
                "account_type": account.account_type,
                "tenant_id": account.tenant_id,
                "dimension_name": dimension_names.get(account.tenant_id, account.tenant_id),
                "opening_balance": str(_money(account_opening)),
                "inflow": str(_money(account_inflow)),
                "outflow": str(_money(account_outflow)),
                "closing_balance": str(account_closing),
            }
        )

    closing_balance = _money(opening_balance + total_inflow - total_outflow)

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "account_summaries": account_summaries,
        "movement_rows": movement_rows,
        "summary": {
            "opening_balance": str(_money(opening_balance)),
            "total_inflow": str(_money(total_inflow)),
            "total_outflow": str(_money(total_outflow)),
            "closing_balance": str(closing_balance),
            "net_change": str(_money(total_inflow - total_outflow)),
        },
    }


def build_account_statement_report(tenant_ids, account_id, from_date, to_date):
    account = Account.objects.get(
        id=account_id,
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        is_postable=True,
    )
    ledger = build_ledger_report(
        tenant_ids=tenant_ids,
        ledger_type="account",
        ledger_key={"code": account.code},
        from_date=from_date,
        to_date=to_date,
        title=f"{account.code} - {account.name}",
    )

    prior = JournalLine.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        journal_entry__date__lt=from_date,
        account_id=account.id,
    ).aggregate(
        debit=Coalesce(Sum("debit"), Decimal("0.00")),
        credit=Coalesce(Sum("credit"), Decimal("0.00")),
    )
    opening_balance = _balance_for_account(
        account,
        _money(prior["debit"]),
        _money(prior["credit"]),
    )
    period_totals = JournalLine.objects.filter(
        tenant_id__in=tenant_ids,
        deleted_at__isnull=True,
        journal_entry__deleted_at__isnull=True,
        journal_entry__date__gte=from_date,
        journal_entry__date__lte=to_date,
        account_id=account.id,
    ).aggregate(
        debit=Coalesce(Sum("debit"), Decimal("0.00")),
        credit=Coalesce(Sum("credit"), Decimal("0.00")),
    )
    closing_balance = _balance_for_account(
        account,
        _money(prior["debit"]) + _money(period_totals["debit"]),
        _money(prior["credit"]) + _money(period_totals["credit"]),
    )

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "account_id": str(account.id),
        "account_code": account.code,
        "account_name": account.name,
        "tenant_id": account.tenant_id,
        "opening_balance": str(opening_balance),
        "closing_balance": str(closing_balance),
        "rows": ledger["rows"],
        "total_debit": ledger["total_debit"],
        "total_credit": ledger["total_credit"],
    }


def build_comparative_profit_and_loss_report(tenant_ids, from_date, to_date):
    period_days = (to_date - from_date).days + 1
    previous_to_date = from_date - timedelta(days=1)
    previous_from_date = previous_to_date - timedelta(days=period_days - 1)

    current = build_profit_and_loss_report(tenant_ids, from_date, to_date)
    previous = build_profit_and_loss_report(tenant_ids, previous_from_date, previous_to_date)

    def _summary_key(summary, key):
        return _money(summary.get(key, Decimal("0.00")))

    current_summary = current["summary"]
    previous_summary = previous["summary"]

    comparison_rows = [
        {
            "label": "Total Revenue",
            "current": current_summary["total_revenue"],
            "previous": previous_summary["total_revenue"],
            "change": str(
                _money(
                    _summary_key(current_summary, "total_revenue")
                    - _summary_key(previous_summary, "total_revenue")
                )
            ),
        },
        {
            "label": "Cost of Goods Sold",
            "current": current_summary["total_cogs"],
            "previous": previous_summary["total_cogs"],
            "change": str(
                _money(
                    _summary_key(current_summary, "total_cogs")
                    - _summary_key(previous_summary, "total_cogs")
                )
            ),
        },
        {
            "label": "Gross Profit",
            "current": current_summary["gross_profit"],
            "previous": previous_summary["gross_profit"],
            "change": str(
                _money(
                    _summary_key(current_summary, "gross_profit")
                    - _summary_key(previous_summary, "gross_profit")
                )
            ),
        },
        {
            "label": "Operating Expenses",
            "current": current_summary["total_expense"],
            "previous": previous_summary["total_expense"],
            "change": str(
                _money(
                    _summary_key(current_summary, "total_expense")
                    - _summary_key(previous_summary, "total_expense")
                )
            ),
        },
        {
            "label": "Taxation",
            "current": current_summary["total_tax"],
            "previous": previous_summary["total_tax"],
            "change": str(
                _money(
                    _summary_key(current_summary, "total_tax")
                    - _summary_key(previous_summary, "total_tax")
                )
            ),
        },
        {
            "label": "Net Profit / (Loss)",
            "current": current_summary["net_profit"],
            "previous": previous_summary["net_profit"],
            "change": str(
                _money(
                    _summary_key(current_summary, "net_profit")
                    - _summary_key(previous_summary, "net_profit")
                )
            ),
        },
    ]

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "previous_from_date": previous_from_date.isoformat(),
        "previous_to_date": previous_to_date.isoformat(),
        "comparison_rows": comparison_rows,
        "current": current,
        "previous": previous,
    }


def build_expense_analysis_report(tenant_ids, from_date, to_date):
    from accounts.models import ExpenseLine

    dimension_names = _dimension_name_map(tenant_ids)
    expense_lines = (
        ExpenseLine.objects.filter(
            deleted_at__isnull=True,
            expense__deleted_at__isnull=True,
            expense__date__gte=from_date,
            expense__date__lte=to_date,
        )
        .filter(
            Q(tenant_id__in=tenant_ids)
            | (
                Q(tenant_id="")
                & Q(bank_account__tenant_id__in=tenant_ids)
            )
        )
        .select_related("expense", "expense_account", "bank_account")
        .order_by("expense__date", "expense__expense_number", "created_at")
    )

    grouped = {}
    detail_rows = []
    total_amount = Decimal("0.00")

    for line in expense_lines:
        expense = line.expense
        account = line.expense_account
        line_tenant_id = line.tenant_id or expense.tenant_id
        key = (line_tenant_id, str(account.id))
        amount = _money(line.amount)
        total_amount += amount

        if key not in grouped:
            grouped[key] = {
                "expense_account_id": str(account.id),
                "account_code": account.code,
                "account_name": account.name,
                "tenant_id": line_tenant_id,
                "dimension_name": dimension_names.get(line_tenant_id, line_tenant_id),
                "expense_count": 0,
                "total_amount": Decimal("0.00"),
            }
        grouped[key]["expense_count"] += 1
        grouped[key]["total_amount"] += amount

        detail_rows.append(
            {
                "expense_id": str(expense.id),
                "expense_number": expense.expense_number,
                "date": expense.date.isoformat(),
                "expense_account_id": str(account.id),
                "account_code": account.code,
                "account_name": account.name,
                "bank_account_name": line.bank_account.name,
                "tenant_id": line_tenant_id,
                "dimension_name": dimension_names.get(line_tenant_id, line_tenant_id),
                "amount": str(amount),
                "description": line.description or "",
                "remarks": expense.remarks or "",
            }
        )

    category_rows = []
    for row in grouped.values():
        share = (
            _money((row["total_amount"] / total_amount) * Decimal("100"))
            if total_amount
            else Decimal("0.00")
        )
        category_rows.append(
            {
                **row,
                "total_amount": str(_money(row["total_amount"])),
                "share_percent": str(share),
            }
        )

    category_rows.sort(
        key=lambda row: Decimal(row["total_amount"]),
        reverse=True,
    )

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "category_rows": category_rows,
        "detail_rows": detail_rows,
        "summary": {
            "expense_count": len(detail_rows),
            "category_count": len(category_rows),
            "total_amount": str(_money(total_amount)),
        },
    }


def build_inventory_stock_report(tenant_ids, item_category="both", report_mode="quantity", warehouse_id=None):
    """Stock by quantity or valuation for raw materials, finished goods, or both."""
    from inventory.models import ProductCostState, ProductStock, Stock

    category = (item_category or "both").strip().lower()
    mode = (report_mode or "quantity").strip().lower()
    if category not in {"raw_materials", "finished_goods", "both"}:
        category = "both"
    if mode not in {"quantity", "valuation"}:
        mode = "quantity"

    dimension_names = _dimension_name_map(tenant_ids)
    rows = []
    include_raw = category in {"raw_materials", "both"}
    include_finished = category in {"finished_goods", "both"}

    cost_by_product = {}
    if include_finished:
        for state in ProductCostState.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
        ).only("product_id", "average_cost", "total_value", "total_quantity"):
            cost_by_product[str(state.product_id)] = state

    if include_raw:
        raw_qs = Stock.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            raw_material__deleted_at__isnull=True,
        ).select_related("raw_material", "raw_material__purchase_unit", "warehouse")
        if warehouse_id:
            raw_qs = raw_qs.filter(warehouse_id=warehouse_id)

        for stock in raw_qs:
            qty = _money(stock.quantity)
            unit_cost = _money(stock.raw_material.purchase_price)
            value = _money(qty * unit_cost)
            rows.append(
                {
                    "item_id": str(stock.raw_material_id),
                    "item_name": stock.raw_material.name,
                    "item_code": "",
                    "item_category": "raw_materials",
                    "item_category_label": "Raw Material",
                    "unit": getattr(stock.raw_material.purchase_unit, "name", "") or "-",
                    "warehouse_id": str(stock.warehouse_id),
                    "warehouse_name": stock.warehouse.name,
                    "tenant_id": stock.tenant_id,
                    "dimension_name": dimension_names.get(stock.tenant_id, stock.tenant_id),
                    "quantity": str(qty),
                    "unit_cost": str(unit_cost),
                    "stock_value": str(value),
                }
            )

    if include_finished:
        product_qs = ProductStock.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
        ).select_related("product", "product__unit", "warehouse")
        if warehouse_id:
            product_qs = product_qs.filter(warehouse_id=warehouse_id)

        for stock in product_qs:
            qty = _money(stock.quantity)
            product_id = str(stock.product_id)
            cost_state = cost_by_product.get(product_id)
            if cost_state and _money(cost_state.average_cost) > 0:
                unit_cost = _money(cost_state.average_cost)
            else:
                unit_cost = _money(
                    stock.product.confirmed_unit_cost
                    or stock.product.net_amount
                    or 0
                )
            value = _money(qty * unit_cost)
            rows.append(
                {
                    "item_id": product_id,
                    "item_name": stock.product.name,
                    "item_code": stock.product.sku or "",
                    "item_category": "finished_goods",
                    "item_category_label": "Finished Goods",
                    "unit": getattr(stock.product.unit, "name", "") or "-",
                    "warehouse_id": str(stock.warehouse_id),
                    "warehouse_name": stock.warehouse.name,
                    "tenant_id": stock.tenant_id,
                    "dimension_name": dimension_names.get(stock.tenant_id, stock.tenant_id),
                    "quantity": str(qty),
                    "unit_cost": str(unit_cost),
                    "stock_value": str(value),
                }
            )

    rows.sort(
        key=lambda row: (
            -float(row["stock_value"] if mode == "valuation" else row["quantity"]),
            row["item_name"].lower(),
            row["warehouse_name"].lower(),
        )
    )

    total_quantity = sum((_money(row["quantity"]) for row in rows), Decimal("0.00"))
    total_value = sum((_money(row["stock_value"]) for row in rows), Decimal("0.00"))
    raw_qty = sum(
        (_money(row["quantity"]) for row in rows if row["item_category"] == "raw_materials"),
        Decimal("0.00"),
    )
    raw_value = sum(
        (_money(row["stock_value"]) for row in rows if row["item_category"] == "raw_materials"),
        Decimal("0.00"),
    )
    finished_qty = sum(
        (_money(row["quantity"]) for row in rows if row["item_category"] == "finished_goods"),
        Decimal("0.00"),
    )
    finished_value = sum(
        (_money(row["stock_value"]) for row in rows if row["item_category"] == "finished_goods"),
        Decimal("0.00"),
    )

    return {
        "report_mode": mode,
        "item_category": category,
        "rows": rows,
        "summary": {
            "row_count": len(rows),
            "total_quantity": str(_money(total_quantity)),
            "total_value": str(_money(total_value)),
            "raw_materials_quantity": str(_money(raw_qty)),
            "raw_materials_value": str(_money(raw_value)),
            "finished_goods_quantity": str(_money(finished_qty)),
            "finished_goods_value": str(_money(finished_value)),
        },
    }


def _item_qty(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.0001"))


def _item_ledger_event(
    *,
    date,
    created_at,
    source_type,
    source_id,
    document_type,
    voucher_number,
    party_name="",
    warehouse_id="",
    warehouse_name="",
    tenant_id="",
    remarks="",
    quantity,
    rate,
    amount,
    in_unit_cost=None,
):
    return {
        "date": date,
        "created_at": created_at,
        "source_type": source_type,
        "source_id": str(source_id) if source_id else "",
        "document_type": document_type,
        "voucher_number": voucher_number or "",
        "party_name": party_name or "",
        "warehouse_id": str(warehouse_id) if warehouse_id else "",
        "warehouse_name": warehouse_name or "",
        "tenant_id": tenant_id or "",
        "remarks": remarks or "",
        "quantity": _item_qty(quantity),
        "rate": _money(rate),
        "amount": _money(amount),
        "in_unit_cost": _item_qty(in_unit_cost if in_unit_cost is not None else rate),
    }


def _finalize_item_ledger(events, dimension_names, from_date=None, to_date=None):
    events.sort(
        key=lambda event: (
            event["date"],
            0 if event["quantity"] > 0 else 1,
            event["created_at"] or event["date"],
            event["source_type"],
            event["source_id"],
        )
    )

    running_quantity = Decimal("0")
    running_value = Decimal("0")
    average_cost = Decimal("0")
    opening_quantity = Decimal("0")
    opening_value = Decimal("0")
    rows = []
    purchase_qty = Decimal("0")
    purchase_amount = Decimal("0")
    sales_qty = Decimal("0")
    sales_amount = Decimal("0")
    produced_qty = Decimal("0")
    consumed_qty = Decimal("0")
    qty_in = Decimal("0")
    qty_out = Decimal("0")

    for event in events:
        if to_date and event["date"] > to_date:
            continue

        quantity = event["quantity"]
        if quantity > 0:
            unit_cost = event["in_unit_cost"]
            cost_amount = _money(quantity * unit_cost)
            running_quantity += quantity
            running_value += cost_amount
            average_cost = (
                Decimal("0")
                if running_quantity <= 0
                else _item_qty(running_value / running_quantity)
            )
        else:
            sold_quantity = abs(quantity)
            unit_cost = average_cost
            cost_amount = _money(sold_quantity * average_cost)
            running_quantity -= sold_quantity
            running_value -= cost_amount
            if running_quantity <= 0:
                running_quantity = Decimal("0")
                running_value = Decimal("0")
                average_cost = Decimal("0")
            cost_amount = -cost_amount

        if from_date and event["date"] < from_date:
            opening_quantity = running_quantity
            opening_value = running_value
            continue

        qty_in_value = quantity if quantity > 0 else Decimal("0")
        qty_out_value = abs(quantity) if quantity < 0 else Decimal("0")
        qty_in += qty_in_value
        qty_out += qty_out_value
        source_type = event["source_type"]
        if source_type == "PURCHASE_INVOICE":
            purchase_qty += qty_in_value
            purchase_amount += event["amount"]
        elif source_type == "SALES_INVOICE":
            sales_qty += qty_out_value
            sales_amount += event["amount"]
        elif source_type == "PRODUCTION":
            produced_qty += qty_in_value
        elif source_type == "PRODUCTION_CONSUMPTION":
            consumed_qty += qty_out_value

        rows.append(
            {
                "date": event["date"].isoformat(),
                "document_type": event["document_type"],
                "source_type": source_type,
                "source_id": event["source_id"],
                "voucher_number": event["voucher_number"],
                "party_name": event["party_name"],
                "warehouse_id": event["warehouse_id"],
                "warehouse_name": event["warehouse_name"],
                "tenant_id": event["tenant_id"],
                "dimension_name": dimension_names.get(event["tenant_id"], event["tenant_id"]),
                "remarks": event["remarks"],
                "qty_in": str(_item_qty(qty_in_value)),
                "qty_out": str(_item_qty(qty_out_value)),
                "rate": str(event["rate"]),
                "amount": str(event["amount"]),
                "unit_cost": str(_item_qty(unit_cost)),
                "cost_amount": str(_money(cost_amount)),
                "running_quantity": str(_item_qty(running_quantity)),
                "running_value": str(_money(running_value)),
                "average_cost_after": str(_item_qty(average_cost)),
            }
        )

    if from_date:
        rows.insert(
            0,
            {
                "date": from_date.isoformat(),
                "document_type": "Opening Balance",
                "source_type": "OPENING",
                "source_id": "",
                "voucher_number": "Opening",
                "party_name": "",
                "warehouse_id": "",
                "warehouse_name": "",
                "tenant_id": "",
                "dimension_name": "",
                "remarks": "Balance brought forward",
                "qty_in": str(_item_qty(0)),
                "qty_out": str(_item_qty(0)),
                "rate": str(_money(0)),
                "amount": str(_money(0)),
                "unit_cost": str(_item_qty(opening_value / opening_quantity if opening_quantity else 0)),
                "cost_amount": str(_money(0)),
                "running_quantity": str(_item_qty(opening_quantity)),
                "running_value": str(_money(opening_value)),
                "average_cost_after": str(
                    _item_qty(opening_value / opening_quantity if opening_quantity else 0)
                ),
            },
        )

    closing_quantity = running_quantity
    closing_value = running_value

    return rows, {
        "row_count": max(len(rows) - (1 if from_date else 0), 0),
        "opening_quantity": str(_item_qty(opening_quantity)),
        "opening_value": str(_money(opening_value)),
        "qty_in": str(_item_qty(qty_in)),
        "qty_out": str(_item_qty(qty_out)),
        "purchase_quantity": str(_item_qty(purchase_qty)),
        "purchase_amount": str(_money(purchase_amount)),
        "sales_quantity": str(_item_qty(sales_qty)),
        "sales_amount": str(_money(sales_amount)),
        "produced_quantity": str(_item_qty(produced_qty)),
        "consumed_quantity": str(_item_qty(consumed_qty)),
        "closing_quantity": str(_item_qty(closing_quantity)),
        "closing_value": str(_money(closing_value)),
        "average_cost": str(
            _item_qty(closing_value / closing_quantity if closing_quantity else 0)
        ),
    }


def build_item_ledger_report(
    tenant_ids,
    item_type,
    item_id,
    warehouse_id=None,
    from_date=None,
    to_date=None,
):
    """Per-item inventory ledger: purchases, production, sales, returns, running qty/cost."""
    from inventory.models import (
        OpeningStock,
        Product,
        ProductCostState,
        ProductMaterial,
        ProductStock,
        Production,
        RawMaterial,
        Stock,
    )
    from purchase.models import PurchaseInvoiceLine, PurchaseReturnLine
    from sales.models import SalesInvoiceLine, SalesReturnLine

    category = (item_type or "").strip().lower()
    if category not in {"finished_goods", "raw_materials"}:
        category = "finished_goods"

    dimension_names = _dimension_name_map(tenant_ids)
    events = []

    def matches_warehouse(value):
        return not warehouse_id or str(value) == str(warehouse_id)

    if category == "finished_goods":
        product = (
            Product.objects.filter(
                id=item_id,
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
            .select_related("unit")
            .first()
        )
        if not product:
            return None

        purchase_lines = (
            PurchaseInvoiceLine.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
                invoice__deleted_at__isnull=True,
            )
            .select_related("invoice", "invoice__supplier", "invoice__warehouse")
            .order_by("invoice__date", "created_at")
        )
        for line in purchase_lines:
            if not matches_warehouse(line.invoice.warehouse_id):
                continue
            quantity = _item_qty(line.quantity)
            if quantity <= 0:
                continue
            events.append(
                _item_ledger_event(
                    date=line.invoice.date,
                    created_at=line.created_at,
                    source_type="PURCHASE_INVOICE",
                    source_id=line.invoice_id,
                    document_type="Purchase Invoice",
                    voucher_number=line.invoice.invoice_number,
                    party_name=line.invoice.supplier.name,
                    warehouse_id=line.invoice.warehouse_id,
                    warehouse_name=line.invoice.warehouse.name,
                    tenant_id=line.tenant_id,
                    remarks=line.invoice.remarks,
                    quantity=quantity,
                    rate=line.rate,
                    amount=line.total_amount or line.amount,
                    in_unit_cost=(
                        _item_qty(Decimal(str(line.total_amount or line.amount or 0)) / quantity)
                        if quantity
                        else line.rate
                    ),
                )
            )

        productions = (
            Production.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
            )
            .select_related("warehouse")
            .order_by("date", "created_at")
        )
        for production in productions:
            if not matches_warehouse(production.warehouse_id):
                continue
            quantity = _item_qty(production.quantity)
            if quantity <= 0:
                continue
            unit_cost = product.confirmed_unit_cost or product.net_amount or 0
            events.append(
                _item_ledger_event(
                    date=production.date,
                    created_at=production.created_at,
                    source_type="PRODUCTION",
                    source_id=production.id,
                    document_type="Production",
                    voucher_number="Production",
                    warehouse_id=production.warehouse_id,
                    warehouse_name=production.warehouse.name,
                    tenant_id=production.tenant_id,
                    remarks=f"Produced {product.name}",
                    quantity=quantity,
                    rate=unit_cost,
                    amount=_money(quantity * _money(unit_cost)),
                    in_unit_cost=unit_cost,
                )
            )

        purchase_return_lines = (
            PurchaseReturnLine.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
                purchase_return__deleted_at__isnull=True,
                purchase_return__purchase_invoice__deleted_at__isnull=True,
            )
            .select_related(
                "purchase_return",
                "purchase_return__supplier",
                "purchase_return__purchase_invoice",
                "purchase_return__purchase_invoice__warehouse",
            )
            .order_by("purchase_return__date", "created_at")
        )
        for line in purchase_return_lines:
            invoice = line.purchase_return.purchase_invoice
            if not matches_warehouse(invoice.warehouse_id):
                continue
            quantity = _item_qty(line.quantity)
            if quantity <= 0:
                continue
            events.append(
                _item_ledger_event(
                    date=line.purchase_return.date,
                    created_at=line.created_at,
                    source_type="PURCHASE_RETURN",
                    source_id=line.purchase_return_id,
                    document_type="Purchase Return",
                    voucher_number=line.purchase_return.return_number,
                    party_name=line.purchase_return.supplier.name,
                    warehouse_id=invoice.warehouse_id,
                    warehouse_name=invoice.warehouse.name,
                    tenant_id=line.tenant_id,
                    remarks=line.purchase_return.remarks,
                    quantity=-quantity,
                    rate=line.rate,
                    amount=line.amount,
                    in_unit_cost=line.rate,
                )
            )

        sales_lines = (
            SalesInvoiceLine.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
                invoice__deleted_at__isnull=True,
            )
            .select_related("invoice", "invoice__customer", "invoice__warehouse")
            .order_by("invoice__date", "created_at")
        )
        for line in sales_lines:
            if not matches_warehouse(line.invoice.warehouse_id):
                continue
            quantity = _item_qty(line.quantity)
            if quantity <= 0:
                continue
            events.append(
                _item_ledger_event(
                    date=line.invoice.date,
                    created_at=line.created_at,
                    source_type="SALES_INVOICE",
                    source_id=line.invoice_id,
                    document_type="Sales Invoice",
                    voucher_number=line.invoice.invoice_number,
                    party_name=line.invoice.customer.name,
                    warehouse_id=line.invoice.warehouse_id,
                    warehouse_name=line.invoice.warehouse.name,
                    tenant_id=line.tenant_id,
                    remarks=line.invoice.remarks,
                    quantity=-quantity,
                    rate=line.rate,
                    amount=line.total_amount or line.amount,
                    in_unit_cost=line.cost_used or 0,
                )
            )

        sales_return_lines = (
            SalesReturnLine.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
                sales_return__deleted_at__isnull=True,
                sales_return__sales_invoice__deleted_at__isnull=True,
            )
            .select_related(
                "sales_return",
                "sales_return__customer",
                "sales_return__sales_invoice",
                "sales_return__sales_invoice__warehouse",
                "sales_invoice_line",
            )
            .order_by("sales_return__date", "created_at")
        )
        for line in sales_return_lines:
            invoice = line.sales_return.sales_invoice
            if not matches_warehouse(invoice.warehouse_id):
                continue
            quantity = _item_qty(line.quantity)
            if quantity <= 0:
                continue
            unit_cost = line.sales_invoice_line.cost_used if line.sales_invoice_line_id else 0
            events.append(
                _item_ledger_event(
                    date=line.sales_return.date,
                    created_at=line.created_at,
                    source_type="SALES_RETURN",
                    source_id=line.sales_return_id,
                    document_type="Sales Return",
                    voucher_number=line.sales_return.return_number,
                    party_name=line.sales_return.customer.name,
                    warehouse_id=invoice.warehouse_id,
                    warehouse_name=invoice.warehouse.name,
                    tenant_id=line.tenant_id,
                    remarks=line.sales_return.remarks,
                    quantity=quantity,
                    rate=line.rate,
                    amount=line.amount,
                    in_unit_cost=unit_cost or line.rate,
                )
            )

        component_materials = ProductMaterial.objects.filter(
            tenant_id__in=tenant_ids,
            component_type__in=["FINISHED_GOOD", "ASSEMBLY_PRODUCT"],
            component_product_id=product.id,
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
            product__product_type__in=["ASSEMBLY_PRODUCT", "MANUFACTURED"],
        ).select_related("product")
        parent_ids = {row.product_id for row in component_materials if row.product_id}
        parent_productions = list(
            Production.objects.filter(
                tenant_id__in=tenant_ids,
                product_id__in=parent_ids,
                deleted_at__isnull=True,
            ).select_related("warehouse", "product")
        )
        productions_by_parent = defaultdict(list)
        for production in parent_productions:
            productions_by_parent[production.product_id].append(production)
        for material in component_materials:
            for production in productions_by_parent.get(material.product_id, []):
                if not matches_warehouse(production.warehouse_id):
                    continue
                quantity = _item_qty(Decimal(str(material.quantity or 0)) * Decimal(str(production.quantity or 0)))
                if quantity <= 0:
                    continue
                events.append(
                    _item_ledger_event(
                        date=production.date,
                        created_at=production.created_at,
                        source_type="PRODUCTION_CONSUMPTION",
                        source_id=production.id,
                        document_type="Used in Production",
                        voucher_number="Production",
                        warehouse_id=production.warehouse_id,
                        warehouse_name=production.warehouse.name,
                        tenant_id=production.tenant_id,
                        remarks=f"Used in {production.product.name}",
                        quantity=-quantity,
                        rate=material.rate,
                        amount=_money(quantity * _money(material.rate)),
                        in_unit_cost=material.rate,
                    )
                )

        stock_qty = (
            ProductStock.objects.filter(
                tenant_id__in=tenant_ids,
                product_id=product.id,
                deleted_at__isnull=True,
                **({"warehouse_id": warehouse_id} if warehouse_id else {}),
            ).aggregate(total=Sum("quantity"))["total"]
            or 0
        )
        cost_state = ProductCostState.objects.filter(
            tenant_id__in=tenant_ids,
            product_id=product.id,
            deleted_at__isnull=True,
        ).first()
        item = {
            "id": str(product.id),
            "name": product.name,
            "code": product.sku or "",
            "category": "finished_goods",
            "category_label": "Finished Goods",
            "unit": getattr(product.unit, "name", "") or "-",
            "current_quantity": str(_item_qty(stock_qty)),
            "average_cost": str(_item_qty(cost_state.average_cost if cost_state else (product.confirmed_unit_cost or product.net_amount or 0))),
            "edit_path_type": "product",
        }
    else:
        raw_material = (
            RawMaterial.objects.filter(
                id=item_id,
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
            .select_related("purchase_unit")
            .first()
        )
        if not raw_material:
            return None

        openings = (
            OpeningStock.objects.filter(
                tenant_id__in=tenant_ids,
                raw_material_id=raw_material.id,
                deleted_at__isnull=True,
            )
            .select_related("warehouse")
            .order_by("date", "created_at")
        )
        for opening in openings:
            if not matches_warehouse(opening.warehouse_id):
                continue
            quantity = _item_qty(opening.quantity)
            if quantity <= 0:
                continue
            events.append(
                _item_ledger_event(
                    date=opening.date,
                    created_at=opening.created_at,
                    source_type="OPENING_STOCK",
                    source_id=opening.id,
                    document_type="Opening Stock",
                    voucher_number="Opening Stock",
                    warehouse_id=opening.warehouse_id,
                    warehouse_name=opening.warehouse.name,
                    tenant_id=opening.tenant_id,
                    remarks="Opening stock",
                    quantity=quantity,
                    rate=raw_material.purchase_price,
                    amount=_money(quantity * _money(raw_material.purchase_price)),
                    in_unit_cost=raw_material.purchase_price,
                )
            )

        purchase_lines = (
            PurchaseInvoiceLine.objects.filter(
                tenant_id__in=tenant_ids,
                raw_material_id=raw_material.id,
                deleted_at__isnull=True,
                invoice__deleted_at__isnull=True,
            )
            .select_related("invoice", "invoice__supplier", "invoice__warehouse")
            .order_by("invoice__date", "created_at")
        )
        for line in purchase_lines:
            if not matches_warehouse(line.invoice.warehouse_id):
                continue
            quantity = _item_qty(line.quantity)
            if quantity <= 0:
                continue
            events.append(
                _item_ledger_event(
                    date=line.invoice.date,
                    created_at=line.created_at,
                    source_type="PURCHASE_INVOICE",
                    source_id=line.invoice_id,
                    document_type="Purchase Invoice",
                    voucher_number=line.invoice.invoice_number,
                    party_name=line.invoice.supplier.name,
                    warehouse_id=line.invoice.warehouse_id,
                    warehouse_name=line.invoice.warehouse.name,
                    tenant_id=line.tenant_id,
                    remarks=line.invoice.remarks,
                    quantity=quantity,
                    rate=line.rate,
                    amount=line.total_amount or line.amount,
                    in_unit_cost=(
                        _item_qty(Decimal(str(line.total_amount or line.amount or 0)) / quantity)
                        if quantity
                        else line.rate
                    ),
                )
            )

        component_materials = ProductMaterial.objects.filter(
            tenant_id__in=tenant_ids,
            component_type="RAW_MATERIAL",
            raw_material_id=raw_material.id,
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
            product__product_type__in=["ASSEMBLY_PRODUCT", "MANUFACTURED"],
        ).select_related("product")
        parent_ids = {row.product_id for row in component_materials if row.product_id}
        parent_productions = list(
            Production.objects.filter(
                tenant_id__in=tenant_ids,
                product_id__in=parent_ids,
                deleted_at__isnull=True,
            ).select_related("warehouse", "product")
        )
        productions_by_parent = defaultdict(list)
        for production in parent_productions:
            productions_by_parent[production.product_id].append(production)
        for material in component_materials:
            for production in productions_by_parent.get(material.product_id, []):
                if not matches_warehouse(production.warehouse_id):
                    continue
                quantity = _item_qty(Decimal(str(material.quantity or 0)) * Decimal(str(production.quantity or 0)))
                if quantity <= 0:
                    continue
                events.append(
                    _item_ledger_event(
                        date=production.date,
                        created_at=production.created_at,
                        source_type="PRODUCTION_CONSUMPTION",
                        source_id=production.id,
                        document_type="Used in Production",
                        voucher_number="Production",
                        warehouse_id=production.warehouse_id,
                        warehouse_name=production.warehouse.name,
                        tenant_id=production.tenant_id,
                        remarks=f"Used in {production.product.name}",
                        quantity=-quantity,
                        rate=material.rate or raw_material.purchase_price,
                        amount=_money(quantity * _money(material.rate or raw_material.purchase_price)),
                        in_unit_cost=material.rate or raw_material.purchase_price,
                    )
                )

        stock_qty = (
            Stock.objects.filter(
                tenant_id__in=tenant_ids,
                raw_material_id=raw_material.id,
                deleted_at__isnull=True,
                **({"warehouse_id": warehouse_id} if warehouse_id else {}),
            ).aggregate(total=Sum("quantity"))["total"]
            or 0
        )
        item = {
            "id": str(raw_material.id),
            "name": raw_material.name,
            "code": "",
            "category": "raw_materials",
            "category_label": "Raw Material",
            "unit": getattr(raw_material.purchase_unit, "name", "") or "-",
            "current_quantity": str(_item_qty(stock_qty)),
            "average_cost": str(_money(raw_material.purchase_price)),
            "edit_path_type": "raw_material",
        }

    rows, summary = _finalize_item_ledger(
        events,
        dimension_names,
        from_date=from_date,
        to_date=to_date,
    )
    return {
        "item": item,
        "from_date": from_date.isoformat() if from_date else "",
        "to_date": to_date.isoformat() if to_date else "",
        "warehouse_id": str(warehouse_id) if warehouse_id else "",
        "rows": rows,
        "summary": summary,
    }


def build_intercompany_cash_report(tenant_ids, from_date, to_date):
    """
    Per-dimension cash in/out by voucher plus who-owes-whom from cross-dimension
    bank transfers. Separate bank accounts per company; IC owing = net transfers.
    """
    tenant_ids = list(tenant_ids or [])
    dimension_names = _dimension_name_map(tenant_ids)

    cash_accounts = list(
        Account.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            is_active=True,
            is_postable=True,
            account_type__in=[Account.AccountType.BANK, Account.AccountType.CASH],
        ).order_by("code", "tenant_id", "name")
    )
    cash_account_ids = [account.id for account in cash_accounts]
    accounts_by_tenant = defaultdict(list)
    for account in cash_accounts:
        accounts_by_tenant[account.tenant_id].append(account)

    opening_totals = {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__lt=from_date,
            account_id__in=cash_account_ids,
        )
        .values("account_id")
        .annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }

    period_cash_totals = {
        row["account_id"]: {
            "debit": _money(row["debit"]),
            "credit": _money(row["credit"]),
        }
        for row in JournalLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            journal_entry__deleted_at__isnull=True,
            journal_entry__date__gte=from_date,
            journal_entry__date__lte=to_date,
            account_id__in=cash_account_ids,
        )
        .values("account_id")
        .annotate(
            debit=Coalesce(Sum("debit"), Decimal("0.00")),
            credit=Coalesce(Sum("credit"), Decimal("0.00")),
        )
    }

    receipt_lines = (
        SalesBankReceiptLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            receipt__deleted_at__isnull=True,
            receipt__date__gte=from_date,
            receipt__date__lte=to_date,
        )
        .select_related("receipt", "customer", "bank_account", "sales_invoice")
        .order_by("receipt__date", "receipt__receipt_number", "created_at")
    )

    expense_lines = (
        ExpenseLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            expense__deleted_at__isnull=True,
            expense__date__gte=from_date,
            expense__date__lte=to_date,
        )
        .select_related("expense", "bank_account", "expense_account")
        .order_by("expense__date", "expense__expense_number", "created_at")
    )

    transfers = (
        BankTransfer.objects.filter(
            deleted_at__isnull=True,
            date__gte=from_date,
            date__lte=to_date,
        )
        .filter(
            Q(from_bank_account__tenant_id__in=tenant_ids)
            | Q(to_bank_account__tenant_id__in=tenant_ids)
        )
        .select_related("from_bank_account", "to_bank_account")
        .order_by("date", "transfer_number")
    )

    receipt_by_tenant = defaultdict(lambda: Decimal("0.00"))
    expense_by_tenant = defaultdict(lambda: Decimal("0.00"))
    transfer_in_by_tenant = defaultdict(lambda: Decimal("0.00"))
    transfer_out_by_tenant = defaultdict(lambda: Decimal("0.00"))

    receipt_rows = []
    for line in receipt_lines:
        amount = _money(line.amount)
        receipt_by_tenant[line.tenant_id] += amount
        bank = line.bank_account
        receipt_rows.append(
            {
                "receipt_id": str(line.receipt_id),
                "line_id": str(line.id),
                "voucher_number": line.receipt.receipt_number,
                "date": line.receipt.date.isoformat(),
                "customer_name": (
                    line.customer.business_name if line.customer_id else ""
                ),
                "invoice_number": (
                    line.sales_invoice.invoice_number if line.sales_invoice_id else ""
                ),
                "amount": str(amount),
                "tenant_id": line.tenant_id,
                "dimension_name": dimension_names.get(line.tenant_id, line.tenant_id),
                "bank_account_id": str(bank.id) if bank else "",
                "bank_label": f"{bank.code} — {bank.name}" if bank else "",
                "source_type": JournalEntry.SourceType.SALES_BANK_RECEIPT,
                "source_id": str(line.receipt_id),
            }
        )

    expense_rows = []
    for line in expense_lines:
        amount = _money(line.amount)
        expense_by_tenant[line.tenant_id] += amount
        bank = line.bank_account
        expense_account = line.expense_account
        expense_rows.append(
            {
                "expense_id": str(line.expense_id),
                "line_id": str(line.id),
                "voucher_number": line.expense.expense_number,
                "date": line.expense.date.isoformat(),
                "description": line.description or "",
                "expense_account_label": (
                    f"{expense_account.code} — {expense_account.name}"
                    if expense_account
                    else ""
                ),
                "amount": str(amount),
                "tenant_id": line.tenant_id,
                "dimension_name": dimension_names.get(line.tenant_id, line.tenant_id),
                "bank_account_id": str(bank.id) if bank else "",
                "bank_label": f"{bank.code} — {bank.name}" if bank else "",
                "source_type": JournalEntry.SourceType.EXPENSE,
                "source_id": str(line.expense_id),
            }
        )

    transfer_rows = []
    # pair_key (from, to) -> amount lent (from funds to)
    pair_flows = defaultdict(lambda: Decimal("0.00"))
    for transfer in transfers:
        amount = _money(transfer.amount)
        from_bank = transfer.from_bank_account
        to_bank = transfer.to_bank_account
        from_tenant = from_bank.tenant_id if from_bank else ""
        to_tenant = to_bank.tenant_id if to_bank else ""
        is_cross = bool(from_tenant and to_tenant and from_tenant != to_tenant)

        if from_tenant in tenant_ids:
            transfer_out_by_tenant[from_tenant] += amount
        if to_tenant in tenant_ids:
            transfer_in_by_tenant[to_tenant] += amount

        if is_cross and from_tenant in tenant_ids and to_tenant in tenant_ids:
            pair_flows[(from_tenant, to_tenant)] += amount

        transfer_rows.append(
            {
                "transfer_id": str(transfer.id),
                "voucher_number": transfer.transfer_number,
                "date": transfer.date.isoformat(),
                "amount": str(amount),
                "is_cross_dimension": is_cross,
                "from_tenant_id": from_tenant,
                "from_dimension_name": dimension_names.get(from_tenant, from_tenant),
                "from_bank_label": (
                    f"{from_bank.code} — {from_bank.name}" if from_bank else ""
                ),
                "to_tenant_id": to_tenant,
                "to_dimension_name": dimension_names.get(to_tenant, to_tenant),
                "to_bank_label": (
                    f"{to_bank.code} — {to_bank.name}" if to_bank else ""
                ),
                "remarks": transfer.remarks or "",
                "source_type": JournalEntry.SourceType.BANK_TRANSFER,
                "source_id": str(transfer.id),
            }
        )

    # Net owing: if A transferred more to B than B to A, B owes A the net.
    owing_pairs = []
    seen_pairs = set()
    for (from_tenant, to_tenant), amount_ab in pair_flows.items():
        pair_key = tuple(sorted((from_tenant, to_tenant)))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)
        a, b = pair_key
        a_to_b = _money(pair_flows.get((a, b), Decimal("0.00")))
        b_to_a = _money(pair_flows.get((b, a), Decimal("0.00")))
        net = _money(a_to_b - b_to_a)
        if net == 0:
            continue
        if net > 0:
            creditor, debtor, owed = a, b, net
        else:
            creditor, debtor, owed = b, a, _money(-net)
        related = [
            row
            for row in transfer_rows
            if row["is_cross_dimension"]
            and (
                (row["from_tenant_id"] == a and row["to_tenant_id"] == b)
                or (row["from_tenant_id"] == b and row["to_tenant_id"] == a)
            )
        ]
        owing_pairs.append(
            {
                "creditor_tenant_id": creditor,
                "creditor_name": dimension_names.get(creditor, creditor),
                "debtor_tenant_id": debtor,
                "debtor_name": dimension_names.get(debtor, debtor),
                "amount": str(owed),
                "label": (
                    f"{dimension_names.get(debtor, debtor)} owes "
                    f"{dimension_names.get(creditor, creditor)}"
                ),
                "transfer_ids": [row["transfer_id"] for row in related],
                "transfer_count": len(related),
            }
        )
    owing_pairs.sort(key=lambda row: Decimal(row["amount"]), reverse=True)

    summaries = []
    total_opening = Decimal("0.00")
    total_receipts = Decimal("0.00")
    total_expenses = Decimal("0.00")
    total_transfer_in = Decimal("0.00")
    total_transfer_out = Decimal("0.00")
    total_closing = Decimal("0.00")
    total_shortfall = Decimal("0.00")

    for tenant_id in tenant_ids:
        opening = Decimal("0.00")
        journal_inflow = Decimal("0.00")
        journal_outflow = Decimal("0.00")
        for account in accounts_by_tenant.get(tenant_id, []):
            open_row = opening_totals.get(
                account.id,
                {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
            )
            period_row = period_cash_totals.get(
                account.id,
                {"debit": Decimal("0.00"), "credit": Decimal("0.00")},
            )
            opening += _balance_for_account(
                account,
                open_row["debit"],
                open_row["credit"],
            )
            journal_inflow += period_row["debit"]
            journal_outflow += period_row["credit"]

        receipts = _money(receipt_by_tenant.get(tenant_id, Decimal("0.00")))
        expenses = _money(expense_by_tenant.get(tenant_id, Decimal("0.00")))
        transfers_in = _money(transfer_in_by_tenant.get(tenant_id, Decimal("0.00")))
        transfers_out = _money(transfer_out_by_tenant.get(tenant_id, Decimal("0.00")))
        opening = _money(opening)
        closing = _money(opening + journal_inflow - journal_outflow)

        # Funding gap vs own receipts + transfers in (ignores opening):
        # if expenses + transfers out exceed receipts + transfers in.
        period_own_in = _money(receipts + transfers_in)
        period_own_out = _money(expenses + transfers_out)
        shortfall = max(_money(period_own_out - period_own_in), Decimal("0.00"))
        if closing < 0:
            shortfall = max(shortfall, _money(-closing))

        summaries.append(
            {
                "tenant_id": tenant_id,
                "dimension_name": dimension_names.get(tenant_id, tenant_id),
                "opening_cash": str(opening),
                "receipts": str(receipts),
                "expenses": str(expenses),
                "transfers_in": str(transfers_in),
                "transfers_out": str(transfers_out),
                "closing_cash": str(closing),
                "shortfall": str(shortfall),
            }
        )
        total_opening += opening
        total_receipts += receipts
        total_expenses += expenses
        total_transfer_in += transfers_in
        total_transfer_out += transfers_out
        total_closing += closing
        total_shortfall += shortfall

    summaries.sort(key=lambda row: row["dimension_name"])

    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "summaries": summaries,
        "receipt_rows": receipt_rows,
        "expense_rows": expense_rows,
        "transfer_rows": transfer_rows,
        "owing_pairs": owing_pairs,
        "summary": {
            "dimension_count": len(summaries),
            "opening_cash": str(_money(total_opening)),
            "total_receipts": str(_money(total_receipts)),
            "total_expenses": str(_money(total_expenses)),
            "total_transfers_in": str(_money(total_transfer_in)),
            "total_transfers_out": str(_money(total_transfer_out)),
            "closing_cash": str(_money(total_closing)),
            "total_shortfall": str(_money(total_shortfall)),
            "owing_pair_count": len(owing_pairs),
        },
    }


def build_inventory_ledger_report(
    tenant_ids,
    item_category="both",
    warehouse_id=None,
    from_date=None,
    to_date=None,
):
    """Overall product in, out, and closing balance for the selected period."""
    from inventory.models import OpeningStock, Product, ProductMaterial, Production, RawMaterial
    from purchase.models import PurchaseInvoiceLine, PurchaseReturnLine
    from sales.models import SalesInvoiceLine, SalesReturnLine

    category = (item_category or "both").strip().lower()
    if category not in {"raw_materials", "finished_goods", "both"}:
        category = "both"

    def empty_move():
        return {
            "events": [],
            "opening": Decimal("0"),
            "qty_in": Decimal("0"),
            "qty_out": Decimal("0"),
            "sales_quantity": Decimal("0"),
            "purchase_quantity": Decimal("0"),
            "closing": Decimal("0"),
        }

    product_moves = defaultdict(empty_move)
    raw_moves = defaultdict(empty_move)

    def matches_warehouse(value):
        return not warehouse_id or str(value) == str(warehouse_id)

    def apply_move(bucket, item_id, event_date, signed_qty, kind=""):
        if not item_id or not event_date:
            return
        quantity = _item_qty(signed_qty)
        if quantity == 0:
            return
        if to_date and event_date > to_date:
            return
        bucket[str(item_id)]["events"].append((event_date, quantity, kind))

    def finalize_moves(bucket):
        for row in bucket.values():
            events = sorted(
                row["events"],
                key=lambda event: (event[0], 0 if event[1] > 0 else 1),
            )
            running = Decimal("0")
            opening = Decimal("0")
            qty_in = Decimal("0")
            qty_out = Decimal("0")
            sales_quantity = Decimal("0")
            purchase_quantity = Decimal("0")
            for event_date, quantity, kind in events:
                if quantity > 0:
                    running += quantity
                else:
                    running -= abs(quantity)
                    if running < 0:
                        running = Decimal("0")
                if from_date and event_date < from_date:
                    opening = running
                    continue
                if quantity > 0:
                    qty_in += quantity
                else:
                    qty_out += abs(quantity)
                if kind == "purchase" and quantity > 0:
                    purchase_quantity += quantity
                if kind == "sales" and quantity < 0:
                    sales_quantity += abs(quantity)
            row["opening"] = opening
            row["qty_in"] = qty_in
            row["qty_out"] = qty_out
            row["sales_quantity"] = sales_quantity
            row["purchase_quantity"] = purchase_quantity
            row["closing"] = running

    include_finished = category in {"finished_goods", "both"}
    include_raw = category in {"raw_materials", "both"}

    if include_finished or include_raw:
        purchase_lines = PurchaseInvoiceLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            invoice__deleted_at__isnull=True,
        ).select_related("invoice")
        for line in purchase_lines:
            if not matches_warehouse(line.invoice.warehouse_id):
                continue
            if include_finished and line.product_id:
                apply_move(
                    product_moves,
                    line.product_id,
                    line.invoice.date,
                    line.quantity,
                    kind="purchase",
                )
            if include_raw and line.raw_material_id:
                apply_move(
                    raw_moves,
                    line.raw_material_id,
                    line.invoice.date,
                    line.quantity,
                    kind="purchase",
                )

    if include_finished:
        productions = Production.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        )
        production_qty = {}
        for production in productions:
            if not matches_warehouse(production.warehouse_id):
                continue
            apply_move(
                product_moves,
                production.product_id,
                production.date,
                production.quantity,
            )
            production_qty.setdefault(str(production.product_id), []).append(production)

        purchase_returns = PurchaseReturnLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            purchase_return__deleted_at__isnull=True,
            purchase_return__purchase_invoice__deleted_at__isnull=True,
        ).select_related("purchase_return", "purchase_return__purchase_invoice")
        for line in purchase_returns:
            invoice = line.purchase_return.purchase_invoice
            if not matches_warehouse(invoice.warehouse_id):
                continue
            apply_move(
                product_moves,
                line.product_id,
                line.purchase_return.date,
                -_item_qty(line.quantity),
            )

        sales_lines = SalesInvoiceLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            invoice__deleted_at__isnull=True,
        ).select_related("invoice")
        for line in sales_lines:
            if not matches_warehouse(line.invoice.warehouse_id):
                continue
            apply_move(
                product_moves,
                line.product_id,
                line.invoice.date,
                -_item_qty(line.quantity),
                kind="sales",
            )

        sales_returns = SalesReturnLine.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
            sales_return__deleted_at__isnull=True,
            sales_return__sales_invoice__deleted_at__isnull=True,
        ).select_related("sales_return", "sales_return__sales_invoice")
        for line in sales_returns:
            invoice = line.sales_return.sales_invoice
            if not matches_warehouse(invoice.warehouse_id):
                continue
            apply_move(
                product_moves,
                line.product_id,
                line.sales_return.date,
                line.quantity,
            )

        component_materials = ProductMaterial.objects.filter(
            tenant_id__in=tenant_ids,
            component_type__in=["FINISHED_GOOD", "ASSEMBLY_PRODUCT"],
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
            product__product_type__in=["ASSEMBLY_PRODUCT", "MANUFACTURED"],
        )
        for material in component_materials:
            if not material.component_product_id:
                continue
            for production in production_qty.get(str(material.product_id), []):
                consumed = _item_qty(
                    Decimal(str(material.quantity or 0))
                    * Decimal(str(production.quantity or 0))
                )
                apply_move(
                    product_moves,
                    material.component_product_id,
                    production.date,
                    -consumed,
                )

    if include_raw:
        openings = OpeningStock.objects.filter(
            tenant_id__in=tenant_ids,
            deleted_at__isnull=True,
        )
        for opening in openings:
            if not matches_warehouse(opening.warehouse_id):
                continue
            apply_move(
                raw_moves,
                opening.raw_material_id,
                opening.date,
                opening.quantity,
            )

        if not include_finished:
            productions = Production.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
            production_qty = {}
            for production in productions:
                if not matches_warehouse(production.warehouse_id):
                    continue
                production_qty.setdefault(str(production.product_id), []).append(production)

        raw_materials_used = ProductMaterial.objects.filter(
            tenant_id__in=tenant_ids,
            component_type="RAW_MATERIAL",
            deleted_at__isnull=True,
            product__deleted_at__isnull=True,
            product__product_type__in=["ASSEMBLY_PRODUCT", "MANUFACTURED"],
        )
        for material in raw_materials_used:
            if not material.raw_material_id:
                continue
            for production in production_qty.get(str(material.product_id), []):
                consumed = _item_qty(
                    Decimal(str(material.quantity or 0))
                    * Decimal(str(production.quantity or 0))
                )
                apply_move(
                    raw_moves,
                    material.raw_material_id,
                    production.date,
                    -consumed,
                )

    finalize_moves(product_moves)
    finalize_moves(raw_moves)

    rows = []
    total_in = Decimal("0")
    total_out = Decimal("0")
    total_balance = Decimal("0")

    def add_item(item_type, item_id, name, code, unit, moves):
        nonlocal total_in, total_out, total_balance
        opening = _item_qty(moves.get("opening"))
        qty_in = _item_qty(moves.get("qty_in"))
        qty_out = _item_qty(moves.get("qty_out"))
        balance = _item_qty(moves.get("closing"))
        if qty_in == 0 and qty_out == 0 and balance == 0 and opening == 0:
            return
        total_in += qty_in
        total_out += qty_out
        total_balance += balance
        rows.append(
            {
                "item_id": str(item_id),
                "item_name": name,
                "item_code": code or "",
                "item_type": item_type,
                "item_category_label": (
                    "Raw Material" if item_type == "raw_materials" else "Product"
                ),
                "unit": unit or "-",
                "opening_quantity": str(opening),
                "qty_in": str(qty_in),
                "qty_out": str(qty_out),
                "sales_quantity": str(_item_qty(moves.get("sales_quantity"))),
                "purchase_quantity": str(_item_qty(moves.get("purchase_quantity"))),
                "closing_quantity": str(balance),
                "closing_value": "0.0000",
            }
        )

    if include_finished:
        products = (
            Product.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
            .select_related("unit")
            .order_by("name", "sku")
        )
        for product in products:
            add_item(
                "finished_goods",
                product.id,
                product.name,
                product.sku,
                getattr(product.unit, "name", "") or "-",
                product_moves.get(str(product.id), empty_move()),
            )

    if include_raw:
        materials = (
            RawMaterial.objects.filter(
                tenant_id__in=tenant_ids,
                deleted_at__isnull=True,
            )
            .select_related("purchase_unit")
            .order_by("name")
        )
        for material in materials:
            add_item(
                "raw_materials",
                material.id,
                material.name,
                "",
                getattr(material.purchase_unit, "name", "") or "-",
                raw_moves.get(str(material.id), empty_move()),
            )

    rows.sort(key=lambda row: ((row["item_name"] or "").lower(), row["item_code"]))
    return {
        "from_date": from_date.isoformat() if from_date else "",
        "to_date": to_date.isoformat() if to_date else "",
        "item_category": category,
        "warehouse_id": str(warehouse_id) if warehouse_id else "",
        "rows": rows,
        "summary": {
            "item_count": len(rows),
            "qty_in": str(_item_qty(total_in)),
            "qty_out": str(_item_qty(total_out)),
            "closing_quantity": str(_item_qty(total_balance)),
        },
    }
