from rest_framework.permissions import SAFE_METHODS, IsAuthenticated

from accounts.tenant_ui_permissions import DOCUMENT_READ_WRITE_MODULES


def get_user_allowed_salesman_ids(user):
    if not getattr(user, "parent_user_id", None):
        return []

    data_access = getattr(user, "data_access", None) or {}
    salesman_ids = data_access.get("salesman_ids") or []
    return [str(item) for item in salesman_ids if item]


def filter_queryset_by_allowed_salesmen(queryset, user, field_name="salesman_id"):
    salesman_ids = get_user_allowed_salesman_ids(user)
    if not salesman_ids:
        return queryset
    return queryset.filter(**{f"{field_name}__in": salesman_ids})


def user_can_access_salesman(user, salesman_id):
    salesman_ids = get_user_allowed_salesman_ids(user)
    if not salesman_ids:
        return True
    return str(salesman_id or "") in salesman_ids


def is_tenant_staff_user(user):
    return bool(getattr(user, "parent_user_id", None))


def is_partner_user(user):
    return "partner" in str(getattr(user, "tenant_role", "") or "").strip().lower()


def user_can_see_all_parties(user):
    """Org admins and partner staff can see every customer and supplier."""
    return (not is_tenant_staff_user(user)) or is_partner_user(user)


def filter_parties_for_user(queryset, user):
    """Salesman staff only see parties they created. Admins and partners see all."""
    if user_can_see_all_parties(user):
        return queryset
    return queryset.filter(created_by_id=user.id)


def user_can_access_party(user, party):
    if not party:
        return False
    if user_can_see_all_parties(user):
        return True
    return str(getattr(party, "created_by_id", "") or "") == str(user.id)


def make_document_access_permission(write_key):
    """
    Permission factory for sales/purchase document modules.
    Org admins: full access.
    Staff: SAFE methods need write or *_read; mutating methods need write.
    """
    read_key = DOCUMENT_READ_WRITE_MODULES.get(write_key)

    class DocumentModuleAccessPermission(IsAuthenticated):
        def has_permission(self, request, view):
            if not super().has_permission(request, view):
                return False
            user = request.user
            if not getattr(user, "parent_user_id", None):
                return True
            perms = set(user.ui_permissions or [])
            if request.method in SAFE_METHODS:
                if write_key in perms:
                    return True
                return bool(read_key and read_key in perms)
            return write_key in perms

    DocumentModuleAccessPermission.__name__ = f"{write_key.title().replace('_', '')}AccessPermission"
    return DocumentModuleAccessPermission


PurchaseInvoiceAccessPermission = make_document_access_permission("purchase_invoices")
PurchaseReturnAccessPermission = make_document_access_permission("purchase_returns")
PurchaseBankPaymentAccessPermission = make_document_access_permission(
    "purchase_bank_payments"
)
SalesInvoiceAccessPermission = make_document_access_permission("sales_invoices")
SalesOrderAccessPermission = make_document_access_permission("sales_orders")
SalesReturnAccessPermission = make_document_access_permission("sales_returns")
SalesBankReceiptAccessPermission = make_document_access_permission("sales_bank_receipts")
SalesmanCommissionPaymentAccessPermission = make_document_access_permission(
    "salesman_commission_payments"
)
