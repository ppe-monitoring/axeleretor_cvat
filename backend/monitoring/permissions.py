import secrets

from django.conf import settings
from rest_framework.permissions import SAFE_METHODS, BasePermission
ADMIN, OPERATOR = "Admin", "Operator"

class MLApiKey(BasePermission):
    """POST от ML: заголовок X-API-Key. Если ML_API_KEY пуст, проверка выключена."""

    def has_permission(self, request, view):
        key = getattr(settings, "ML_API_KEY", "")
        if not key:
            return True
        return secrets.compare_digest(request.headers.get("X-API-Key", ""), key)

def has_role(user, *roles) -> bool:
    """Роль = группа Django. Суперпользователь = Admin."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=roles).exists()


def user_role(user):
    if has_role(user, ADMIN):
        return "admin"
    if has_role(user, OPERATOR):
        return "operator"
    return None


class AdminWriteOperatorRead(BasePermission):
    """Admin: всё. Operator: только чтение. Без роли: ничего."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return has_role(request.user, ADMIN, OPERATOR)
        return has_role(request.user, ADMIN)


class OperatorCanChangeStatus(BasePermission):
    """Для нарушений: чтение и PATCH у Admin и Operator."""

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS or request.method == "PATCH":
            return has_role(request.user, ADMIN, OPERATOR)
        return False    