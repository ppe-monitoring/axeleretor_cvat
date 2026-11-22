from django.db.models import Count, Sum
from django.db.models.functions import TruncDay, TruncHour
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import CameraSummary, Violation
from .permissions import AdminWriteOperatorRead


def _datetime_param(params, name):
    raw = params.get(name)
    if not raw:
        return None
    value = parse_datetime(raw)
    if value is None:
        raise ValidationError({name: "Ожидается ISO-дата, например 2026-11-20T12:00:00+03:00 "
                                     "(знак + в URL кодируется как %2B)"})
    return timezone.make_aware(value) if timezone.is_naive(value) else value


def _int_param(params, name):
    raw = params.get(name)
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValidationError({name: "Ожидается число"})


class StatsView(APIView):
    permission_classes = [AdminWriteOperatorRead]

    @extend_schema(
        summary="Статистика нарушений для дашборда",
        responses=OpenApiTypes.OBJECT,
        description=("Ложные срабатывания (false_positive) в подсчёты не входят. "
                     "compliance_percent считается по сводкам ML: 100 * (1 - нарушители / проверенные)."),
        parameters=[
            OpenApiParameter("camera", int), OpenApiParameter("zone", int),
            OpenApiParameter("date_from", str, description="ISO datetime"),
            OpenApiParameter("date_to", str, description="ISO datetime"),
            OpenApiParameter("interval", str, enum=["hour", "day"], description="Шаг графика, по умолчанию hour"),
        ],
    )
    def get(self, request):
        p = request.query_params
        camera, zone = _int_param(p, "camera"), _int_param(p, "zone")
        date_from, date_to = _datetime_param(p, "date_from"), _datetime_param(p, "date_to")
        interval = p.get("interval", "hour")
        if interval not in ("hour", "day"):
            raise ValidationError({"interval": "hour или day"})

        violations = Violation.objects.all()
        summaries = CameraSummary.objects.all()
        if camera:
            violations, summaries = violations.filter(camera_id=camera), summaries.filter(camera_id=camera)
        if zone:
            violations, summaries = violations.filter(zone_id=zone), summaries.filter(zone_id=zone)
        if date_from:
            violations, summaries = (violations.filter(timestamp__gte=date_from),
                                     summaries.filter(timestamp__gte=date_from))
        if date_to:
            violations, summaries = (violations.filter(timestamp__lte=date_to),
                                     summaries.filter(timestamp__lte=date_to))

        real = violations.exclude(status=Violation.Status.FALSE_POSITIVE)
        by_status = {r["status"]: r["n"]
                     for r in violations.order_by().values("status").annotate(n=Count("id"))}
        by_code = list(real.order_by().values("code").annotate(count=Count("id")).order_by("-count"))
        by_zone = [
            {"zone": r["zone"], "zone_name": r["zone__name"], "camera": r["camera"], "count": r["count"]}
            for r in real.order_by().values("zone", "zone__name", "camera")
                         .annotate(count=Count("id")).order_by("-count")
        ]
        trunc = TruncDay if interval == "day" else TruncHour
        timeline = list(real.annotate(bucket=trunc("timestamp")).order_by()
                            .values("bucket").annotate(count=Count("id")).order_by("bucket"))

        agg = summaries.aggregate(checked=Sum("people_checked"), violators=Sum("violators"))
        checked, violators = agg["checked"] or 0, agg["violators"] or 0
        compliance = round(100 * (1 - violators / checked), 1) if checked else None

        return Response({
            "interval": interval,
            "totals": {
                "violations": real.count(),
                "by_status": by_status,
                "people_checked": checked,
                "violators": violators,
                "compliance_percent": compliance,
            },
            "by_code": by_code,
            "by_zone": by_zone,
            "timeline": timeline,
        })