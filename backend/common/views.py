from django.utils.timezone import now
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from common.models import Notification
from common.search import search_app


def _serialize_notification(item):
    return {
        "id": str(item.id),
        "kind": item.kind,
        "title": item.title,
        "body": item.body,
        "link_path": item.link_path,
        "entity_type": item.entity_type,
        "entity_id": item.entity_id,
        "is_read": bool(item.read_at),
        "read_at": item.read_at.isoformat() if item.read_at else None,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "actor_name": (
            (item.actor.username if item.actor_id and item.actor else "") or ""
        ),
    }


class GlobalSearchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = request.query_params.get("q", "")
        try:
            limit = int(request.query_params.get("limit", 5))
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 20))
        payload = search_app(request, query, limit=limit)
        return Response(payload)


class NotificationListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            limit = int(request.query_params.get("limit", 30))
        except (TypeError, ValueError):
            limit = 30
        limit = max(1, min(limit, 100))
        queryset = (
            Notification.objects.filter(recipient=request.user)
            .select_related("actor")
            .order_by("-created_at")[:limit]
        )
        unread_count = Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        ).count()
        return Response(
            {
                "data": [_serialize_notification(item) for item in queryset],
                "unread_count": unread_count,
            }
        )


class NotificationUnreadCountView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        unread_count = Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        ).count()
        latest = (
            Notification.objects.filter(recipient=request.user)
            .order_by("-created_at")
            .values_list("id", "created_at")
            .first()
        )
        return Response(
            {
                "unread_count": unread_count,
                "latest_id": str(latest[0]) if latest else "",
                "latest_created_at": latest[1].isoformat() if latest else None,
            }
        )


class NotificationMarkReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, notification_id):
        updated = Notification.objects.filter(
            id=notification_id,
            recipient=request.user,
            read_at__isnull=True,
        ).update(read_at=now())
        unread_count = Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        ).count()
        return Response({"updated": updated, "unread_count": unread_count})


class NotificationMarkAllReadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        updated = Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        ).update(read_at=now())
        return Response({"updated": updated, "unread_count": 0})
