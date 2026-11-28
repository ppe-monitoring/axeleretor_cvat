import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.contrib.auth import get_user_model
from django.db import transaction

from .models import Notification

logger = logging.getLogger(__name__)


def push_to_ws(notifications):
    """Отправка в WebSocket. Ошибка здесь не должна ломать приём событий от ML."""
    try:
        layer = get_channel_layer()
        for n in notifications:
            async_to_sync(layer.group_send)(f"user_{n.recipient_id}", {
                "type": "notify",
                "payload": {"id": n.id, "text": n.text, "personal": n.personal,
                            "violation_id": n.violation_id},
            })
    except Exception:
        logger.exception("WebSocket push failed")


def notify_violation(v):
    User = get_user_model()
    managers = User.objects.filter(groups__name__in=["Admin", "Manager"]).distinct()
    items = [Notification(recipient=u, violation=v,
                          text=f"{v.get_code_display()}: {v.camera.name}") for u in managers]
    if v.employee and v.employee.user_id:     # персональное, если есть привязка
        items.append(Notification(recipient_id=v.employee.user_id, violation=v, personal=True,
                                  text=f"Зафиксировано нарушение: {v.get_code_display()}"))
    created = Notification.objects.bulk_create(items)
    transaction.on_commit(lambda: push_to_ws(created))