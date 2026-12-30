from django.contrib.auth import get_user_model
from django.db.models import Q

from accounts.dimensions import get_user_active_dimension_codes
from common.models import Notification

User = get_user_model()


def is_partner_user(user):
    return "partner" in str(getattr(user, "tenant_role", "") or "").strip().lower()


def is_salesman_staff_user(user):
    """Staff salesman accounts: tenant children who are not partners."""
    return bool(getattr(user, "parent_user_id", None)) and not is_partner_user(user)


def _org_owner_id(user):
    return getattr(user, "parent_user_id", None) or getattr(user, "id", None)


def _user_can_see_sales_orders(user):
    if not getattr(user, "parent_user_id", None):
        return True
    perms = set(getattr(user, "ui_permissions", None) or [])
    return "sales_orders" in perms or "sales_orders_read" in perms


def _user_can_access_tenant(user, tenant_id):
    if not tenant_id:
        return True
    codes = get_user_active_dimension_codes(user)
    if not codes:
        return str(getattr(user, "tenant_id", "") or "") == str(tenant_id)
    return str(tenant_id) in {str(code) for code in codes}


def sales_order_notification_recipients(order, creator):
    org_id = _org_owner_id(creator)
    if not org_id:
        return []

    candidates = User.objects.filter(
        Q(id=org_id) | Q(parent_user_id=org_id),
        is_active=True,
    ).exclude(id=getattr(creator, "id", None))

    recipients = []
    for user in candidates:
        is_admin = not getattr(user, "parent_user_id", None)
        if not is_admin and not is_partner_user(user):
            continue
        if not _user_can_see_sales_orders(user):
            continue
        if not _user_can_access_tenant(user, order.tenant_id):
            continue
        recipients.append(user)
    return recipients


def notify_sales_order_created(order, creator):
    """Alert admin and partner accounts when a salesman creates a sales order."""
    if not is_salesman_staff_user(creator):
        return []

    customer_name = ""
    if getattr(order, "customer_id", None) and getattr(order, "customer", None):
        customer_name = (order.customer.business_name or "").strip()

    actor_name = (
        (getattr(creator, "first_name", "") or "").strip()
        or (getattr(creator, "username", "") or "").strip()
        or "Salesman"
    )
    order_number = order.order_number or "sales order"
    title = f"New sales order {order_number}"
    body_parts = [f"{actor_name} created {order_number}"]
    if customer_name:
        body_parts.append(f"for {customer_name}")
    body = " ".join(body_parts) + "."

    created = []
    for recipient in sales_order_notification_recipients(order, creator):
        created.append(
            Notification.objects.create(
                tenant_id=order.tenant_id or "",
                recipient=recipient,
                actor=creator,
                kind="sales_order_created",
                title=title,
                body=body,
                link_path="/sales-orders",
                entity_type="sales_order",
                entity_id=str(order.id),
            )
        )
    return created
