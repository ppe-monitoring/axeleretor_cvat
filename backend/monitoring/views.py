import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)

from rest_framework import mixins, viewsets
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Camera,
    CameraSummary,
    ModelEvaluation,
    PPERule,
    VideoFile,
    Violation,
    Zone,
)
from .permissions import (
    AdminWriteManagerRead,
    MLApiKey,
    ViolationAccess,
    user_role,
)
from .recommendations import (
    employee_recommendations,
    manager_recommendations,
)
from .serializers import (
    CameraSerializer,
    CameraSummarySerializer,
    ModelEvaluationSerializer,
    PPERuleSerializer,
    VideoFileSerializer,
    ViolationEventSerializer,
    ViolationSerializer,
    ViolationStatusSerializer,
    ZoneSerializer,
)
from .services import register_event


logger = logging.getLogger(__name__)


API_KEY_PARAM = OpenApiParameter(
    "X-API-Key",
    str,
    OpenApiParameter.HEADER,
    required=False,
    description="Ключ ML-модуля (обязателен, если на сервере задан ML_API_KEY)",
)


# ============================================================
# КАМЕРЫ
# ============================================================

@extend_schema_view(
    list=extend_schema(
        summary="Камеры (ml_online = ML присылал сводку за последние 3 минуты)"
    ),
)
class CameraViewSet(viewsets.ModelViewSet):
    serializer_class = CameraSerializer
    permission_classes = [AdminWriteManagerRead]

    def get_queryset(self):
        return (
            Camera.objects
            .annotate(ml_last_seen=Max("summaries__timestamp"))
            .order_by("id")
        )


# ============================================================
# ЗОНЫ
# ============================================================

@extend_schema_view(
    list=extend_schema(
        summary="Список зон с правилами СИЗ",
        parameters=[
            OpenApiParameter("camera", int, description="Фильтр по камере")
        ],
    ),
)
class ZoneViewSet(viewsets.ModelViewSet):
    serializer_class = ZoneSerializer
    permission_classes = [AdminWriteManagerRead]

    def get_queryset(self):
        qs = Zone.objects.all().prefetch_related("rules").order_by("id")
        camera = self.request.query_params.get("camera")
        return qs.filter(camera_id=camera) if camera else qs


# ============================================================
# ML: ПОЛУЧЕНИЕ ЗОН И ПРАВИЛ СИЗ
# ============================================================

class MLZonesView(APIView):
    """Конфигурация активных зон и обязательных СИЗ для ML."""

    authentication_classes = []
    permission_classes = [MLApiKey]

    def get(self, request):
        camera_id = request.query_params.get("camera_id")

        if not camera_id:
            raise ValidationError({
                "camera_id": "Необходимо указать ID камеры"
            })

        try:
            camera_id = int(camera_id)
        except (TypeError, ValueError):
            raise ValidationError({
                "camera_id": "ID камеры должен быть числом"
            })

        camera = Camera.objects.filter(pk=camera_id).first()

        if not camera:
            raise ValidationError({
                "camera_id": "Камера не найдена"
            })

        zones = (
            Zone.objects
            .filter(camera_id=camera_id, is_active=True)
            .prefetch_related("rules")
            .order_by("id")
        )

        result = []

        for zone in zones:
            active_rules = zone.rules.filter(is_active=True)

            result.append({
                "id": zone.id,
                "camera_id": camera.id,
                "name": zone.name,
                "polygon": zone.polygon,
                "is_dangerous": zone.is_dangerous,
                "required_ppe": list(
                    active_rules.values_list("code", flat=True)
                ),
            })

        return Response({
            "camera_id": camera.id,
            "zones": result,
        })


# ============================================================
# ML: АВТОМАТИЧЕСКАЯ ОЧЕРЕДЬ ВИДЕО
# ============================================================

class MLVideoQueueView(APIView):
    """
    Очередь видео для ML-worker.

    POST action=claim:
        Атомарно забирает следующее ожидающее видео.

    POST status=completed:
        Отмечает видео как обработанное.

    POST status=failed:
        Отмечает видео как завершившееся с ошибкой.
    """

    authentication_classes = []
    permission_classes = [MLApiKey]

    def post(self, request):
        action = request.data.get("action")

        # ----------------------------------------------------
        # Получить следующее видео из очереди
        # ----------------------------------------------------

        if action == "claim":
            with transaction.atomic():
                video = (
                    VideoFile.objects
                    .select_for_update(skip_locked=True)
                    .filter(
                        processing_status=VideoFile.ProcessingStatus.PENDING,
                        camera__isnull=False,
                    )
                    .select_related("camera")
                    .order_by("uploaded_at")
                    .first()
                )

                if video is None:
                    return Response({
                        "video": None,
                        "message": "Нет видео, ожидающих обработки",
                    })

                video.processing_status = (
                    VideoFile.ProcessingStatus.PROCESSING
                )
                video.processing_error = ""
                video.processed_at = None

                video.save(update_fields=[
                    "processing_status",
                    "processing_error",
                    "processed_at",
                    "updated_at",
                ])

                return Response({
                    "video": {
                        "id": video.id,
                        "camera_id": video.camera_id,
                        "file_path": video.file.name,
                        "original_name": video.original_name,
                        "processing_status": video.processing_status,
                    }
                })

        # ----------------------------------------------------
        # Обновить статус обработки
        # ----------------------------------------------------

        video_id = request.data.get("video_id")
        status = request.data.get("status")
        error = request.data.get("error", "")

        if not video_id:
            raise ValidationError({
                "video_id": "Необходимо указать ID видео"
            })

        allowed_statuses = {
            VideoFile.ProcessingStatus.COMPLETED,
            VideoFile.ProcessingStatus.FAILED,
        }

        if status not in allowed_statuses:
            raise ValidationError({
                "status": "Допустимые статусы: completed, failed"
            })

        with transaction.atomic():
            video = (
                VideoFile.objects
                .select_for_update()
                .filter(pk=video_id)
                .first()
            )

            if video is None:
                raise ValidationError({
                    "video_id": "Видео не найдено"
                })

            if video.processing_status != (
                VideoFile.ProcessingStatus.PROCESSING
            ):
                raise ValidationError({
                    "status": "Видео не находится в процессе обработки"
                })

            video.processing_status = status

            if status == VideoFile.ProcessingStatus.FAILED:
                video.processing_error = str(error)[:5000]
            else:
                video.processing_error = ""

            video.processed_at = timezone.now()

            video.save(update_fields=[
                "processing_status",
                "processing_error",
                "processed_at",
                "updated_at",
            ])

        return Response({
            "id": video.id,
            "processing_status": video.processing_status,
            "processed_at": video.processed_at,
        })


# ============================================================
# ПРАВИЛА СИЗ
# ============================================================

class PPERuleViewSet(viewsets.ModelViewSet):
    queryset = PPERule.objects.all().order_by("id")
    serializer_class = PPERuleSerializer
    permission_classes = [AdminWriteManagerRead]


# ============================================================
# ВИДЕОФАЙЛЫ
# ============================================================

class VideoFileViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = VideoFile.objects.all().order_by("-uploaded_at")
    serializer_class = VideoFileSerializer
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [AdminWriteManagerRead]


# ============================================================
# СВОДКИ ОТ ML
# ============================================================

@extend_schema_view(
    list=extend_schema(
        summary="Сводки от ML (сколько людей проверено / нарушителей)",
        parameters=[
            OpenApiParameter("camera", int),
            OpenApiParameter("date_from", str, description="ISO datetime"),
        ],
    ),
    create=extend_schema(
        summary="Сводка от ML раз в минуту (также признак «ML работает»)",
        parameters=[API_KEY_PARAM],
        examples=[
            OpenApiExample(
                "Пример",
                request_only=True,
                value={
                    "camera_id": 1,
                    "timestamp": "2026-11-20T12:01:00+03:00",
                    "people_checked": 12,
                    "violators": 2,
                    "model_version": "yolov8n-ppe-0.3",
                },
            )
        ],
    ),
)
class CameraSummaryViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = CameraSummarySerializer
    permission_classes = [AdminWriteManagerRead]

    def get_permissions(self):
        return (
            [MLApiKey()]
            if self.action == "create"
            else super().get_permissions()
        )

    def get_queryset(self):
        qs = CameraSummary.objects.all()
        params = self.request.query_params

        if params.get("camera"):
            qs = qs.filter(camera_id=params["camera"])

        if params.get("date_from"):
            date_from = parse_datetime(params["date_from"])
            if date_from:
                qs = qs.filter(timestamp__gte=date_from)

        return qs


# ============================================================
# ПРИМЕР СОБЫТИЯ О НАРУШЕНИИ
# ============================================================

EXAMPLE = {
    "event_id": "run42-t7-f120",
    "camera_id": 1,
    "zone_id": 1,
    "video_id": 5,
    "track_id": 7,
    "frame_number": 120,
    "timestamp": "2026-11-20T12:00:03+03:00",
    "frame_width": 1280,
    "frame_height": 720,
    "model_version": "yolov8n-ppe-0.3",
    "bbox": [185.2, 40.1, 410.7, 520.3],
    "violations": [
        {"code": "NO_HELMET", "confidence": 0.91},
        {"code": "NO_VEST", "confidence": 0.84},
    ],
}


# ============================================================
# НАРУШЕНИЯ
# ============================================================

@extend_schema_view(
    list=extend_schema(
        summary="Лента нарушений",
        parameters=[
            OpenApiParameter("camera", int),
            OpenApiParameter("zone", int),
            OpenApiParameter("video", int),
            OpenApiParameter("code", str, description="Например NO_HELMET"),
            OpenApiParameter(
                "status",
                str,
                description="new / confirmed / false_positive",
            ),
            OpenApiParameter("date_from", str, description="ISO datetime"),
            OpenApiParameter("date_to", str, description="ISO datetime"),
        ],
    ),
    create=extend_schema(
        summary="Приём нарушений от ML",
        description=(
            "Одно событие = один человек на кадре, можно прислать список событий. "
            "bbox это рамка человека. Склейка: камера + зона + track_id + код, "
            "пауза больше 5 секунд начинает новый инцидент. Повтор с тем же event_id "
            "не создаёт дублей. Список: 201 всё принято, 207 часть отклонена, "
            "400 всё отклонено."
        ),
        request=ViolationEventSerializer,
        parameters=[API_KEY_PARAM],
        examples=[
            OpenApiExample(
                "Пример от ML",
                value=EXAMPLE,
                request_only=True,
            )
        ],
    ),
    partial_update=extend_schema(
        summary="Сменить статус: new / confirmed / false_positive"
    ),
)
class ViolationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    http_method_names = ["get", "post", "patch", "head", "options"]
    permission_classes = [ViolationAccess]

    def get_serializer_class(self):
        if self.action == "partial_update":
            return ViolationStatusSerializer
        return ViolationSerializer

    def get_permissions(self):
        return (
            [MLApiKey()]
            if self.action == "create"
            else super().get_permissions()
        )

    def get_queryset(self):
        qs = Violation.objects.select_related(
            "camera",
            "zone",
            "video",
        )

        params = self.request.query_params

        filters = (
            ("camera", "camera_id"),
            ("zone", "zone_id"),
            ("video", "video_id"),
            ("code", "code"),
            ("status", "status"),
            ("priority", "priority"),
        )

        for param, field in filters:
            if params.get(param):
                qs = qs.filter(**{field: params[param]})

        if params.get("date_from"):
            date_from = parse_datetime(params["date_from"])
            if date_from:
                qs = qs.filter(timestamp__gte=date_from)

        if params.get("date_to"):
            date_to = parse_datetime(params["date_to"])
            if date_to:
                qs = qs.filter(timestamp__lte=date_to)

        if user_role(self.request.user) == "employee":
            qs = qs.filter(employee__user=self.request.user)

        return qs

    def create(self, request, *args, **kwargs):
        many = isinstance(request.data, list)
        items = request.data if many else [request.data]

        valid = []
        errors = []

        for index, item in enumerate(items):
            serializer = ViolationEventSerializer(data=item)

            if serializer.is_valid():
                valid.append((index, serializer.validated_data))
            else:
                logger.warning(
                    "Отклонено событие #%s: %s",
                    index,
                    serializer.errors,
                )
                errors.append({
                    "index": index,
                    "errors": serializer.errors,
                })

        valid.sort(key=lambda item: item[1]["timestamp"])

        results = []

        for index, data in valid:
            try:
                result = register_event(data)
            except Exception:
                logger.exception(
                    "Ошибка сохранения события #%s",
                    index,
                )
                errors.append({
                    "index": index,
                    "errors": {"detail": "Ошибка сохранения"},
                })
                continue

            if result is None:
                results.append({
                    "index": index,
                    "duplicate": True,
                    "incidents": [],
                })
                continue

            results.append({
                "index": index,
                "duplicate": False,
                "incidents": [
                    {
                        "id": violation.id,
                        "code": violation.code,
                        "created": created,
                        "frames_count": violation.frames_count,
                    }
                    for violation, created in result
                ],
            })

        results.sort(key=lambda item: item["index"])

        if not many:
            if errors:
                return Response(errors[0]["errors"], status=400)

            result = results[0]
            created = any(
                incident["created"]
                for incident in result["incidents"]
            )

            return Response(
                {"results": results},
                status=201 if created else 200,
            )

        code = 201 if not errors else (207 if results else 400)

        return Response(
            {
                "saved": len(results),
                "rejected": len(errors),
                "results": results,
                "errors": errors,
            },
            status=code,
        )


# ============================================================
# ТЕКУЩИЙ ПОЛЬЗОВАТЕЛЬ
# ============================================================

class MeView(APIView):
    """Кто я: фронтенд по role показывает или скрывает кнопки."""

    @extend_schema(
        summary="Текущий пользователь и его роль (admin / manager / employee / null)",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        return Response({
            "username": request.user.username,
            "role": user_role(request.user),
        })


# ============================================================
# РЕКОМЕНДАЦИИ
# ============================================================

class RecommendationsView(APIView):
    """Менеджер/админ: общие рекомендации. Сотрудник: персональные."""

    @extend_schema(
        summary="Рекомендации по статистике нарушений",
        responses=OpenApiTypes.OBJECT,
        parameters=[
            OpenApiParameter(
                "days",
                int,
                description="Период в днях, по умолчанию 7",
            ),
            OpenApiParameter(
                "zone",
                int,
                description="Только эта зона (для менеджера)",
            ),
        ],
    )
    def get(self, request):
        try:
            days = min(
                max(int(request.query_params.get("days", 7)), 1),
                90,
            )
            zone = (
                int(request.query_params["zone"])
                if request.query_params.get("zone")
                else None
            )
        except ValueError:
            raise ValidationError({
                "detail": "days и zone должны быть числами"
            })

        since = timezone.now() - timedelta(days=days)
        role = user_role(request.user)

        if role in ("admin", "manager"):
            items = manager_recommendations(since, zone=zone)
        elif role == "employee":
            employee = getattr(
                request.user,
                "employee_profile",
                None,
            )
            items = (
                employee_recommendations(employee, since)
                if employee
                else []
            )
        else:
            raise PermissionDenied()

        return Response({
            "days": days,
            "scope": role,
            "count": len(items),
            "results": items,
        })


# ============================================================
# ОЦЕНКА МОДЕЛИ
# ============================================================

class ModelEvaluationViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """ML присылает tp/fp/fn по каждому типу СИЗ."""

    queryset = ModelEvaluation.objects.all()
    serializer_class = ModelEvaluationSerializer
    permission_classes = [AdminWriteManagerRead]

    def get_permissions(self):
        return (
            [MLApiKey()]
            if self.action == "create"
            else super().get_permissions()
        )