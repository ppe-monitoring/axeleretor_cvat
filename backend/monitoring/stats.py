from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from django.db.models import Case, CharField, Count, Q, Sum, Value, When
from django.db.models.functions import TruncDay, TruncHour, TruncTime, TruncWeek
from .models import CameraSummary, Shift, Violation, ModelEvaluation

from .permissions import AdminWriteManagerRead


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

def _shift_case(shifts):
    """CASE WHEN по времени суток -> название смены (смены через полночь поддерживаются)."""
    whens = []
    for s in shifts:
        if s.start < s.end:
            cond = Q(local_time__gte=s.start, local_time__lt=s.end)
        else:
            cond = Q(local_time__gte=s.start) | Q(local_time__lt=s.end)
        whens.append(When(cond, then=Value(s.name)))
    return Case(*whens, default=Value("Вне смен"), output_field=CharField())


class StatsView(APIView):
    permission_classes = [AdminWriteManagerRead]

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

        by_shift = []
        shifts = list(Shift.objects.all())
        if shifts:
            case = _shift_case(shifts)
            counts = {r["shift"]: r["count"] for r in
                      real.annotate(local_time=TruncTime("timestamp")).annotate(shift=case)
                          .order_by().values("shift").annotate(count=Count("id"))}
            checks = {r["shift"]: r for r in
                      summaries.annotate(local_time=TruncTime("timestamp")).annotate(shift=case)
                               .order_by().values("shift")
                               .annotate(checked=Sum("people_checked"), violators=Sum("violators"))}
            for name in [s.name for s in shifts] + ["Вне смен"]:
                c, k = counts.get(name, 0), checks.get(name)
                chk = (k["checked"] or 0) if k else 0
                vio = (k["violators"] or 0) if k else 0
                if name == "Вне смен" and not c and not chk:
                    continue
                by_shift.append({"shift": name, "violations": c, "people_checked": chk,
                                 "compliance_percent": round(100 * (1 - vio / chk), 1) if chk else None})

        return Response({
            "interval": interval,
            "totals": {
                "violations": real.count(),
                "by_status": by_status,
                "people_checked": checked,
                "violators": violators,
                "compliance_percent": compliance,
            },
            "by_shift": by_shift,
            "timeline": timeline,
            "by_code": by_code,
            "by_zone": by_zone,
            "timeline": timeline,
        })
def _ratio(a, b):
    return round(a / b, 3) if b else None


class ModelMetricsView(APIView):
    permission_classes = [AdminWriteManagerRead]

    @extend_schema(summary="Метрики модели: по проверкам операторов и по размеченным данным",
                   responses=OpenApiTypes.OBJECT)
    def get(self, request):
        # 1) Оценка по статусам: подтверждено / ложное срабатывание (recall так не посчитать)
        review = {}
        for r in Violation.objects.order_by().values("model_version", "code", "status").annotate(n=Count("id")):
            key = (r["model_version"], r["code"])
            review.setdefault(key, {"confirmed": 0, "false_positive": 0, "new": 0})[r["status"]] = r["n"]
        review_rows = [{"model_version": mv, "code": code, **v,
                        "precision_estimate": _ratio(v["confirmed"], v["confirmed"] + v["false_positive"])}
                       for (mv, code), v in sorted(review.items())]

        # 2) Проверка на размеченных данных: последняя запись по (версия модели, код)
        latest = {}
        for e in ModelEvaluation.objects.order_by("-created_at"):
            latest.setdefault((e.model_version, e.code), e)
        evaluation = []
        for (mv, code), e in sorted(latest.items()):
            precision, recall = _ratio(e.tp, e.tp + e.fp), _ratio(e.tp, e.tp + e.fn)
            f1 = round(2 * precision * recall / (precision + recall), 3) if precision and recall else None
            evaluation.append({"model_version": mv, "code": code, "dataset": e.dataset,
                               "tp": e.tp, "fp": e.fp, "fn": e.fn,
                               "precision": precision, "recall": recall, "f1": f1,
                               "evaluated_at": e.created_at})
        return Response({"review": review_rows, "evaluation": evaluation})