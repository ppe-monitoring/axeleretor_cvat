from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .stats import ModelMetricsView, StatsView        
from .views import (CameraSummaryViewSet, CameraViewSet, MeView, PPERuleViewSet,
                    VideoFileViewSet, ViolationViewSet, ZoneViewSet, RecommendationsView,
                    ModelEvaluationViewSet)
router = DefaultRouter()
router.register("cameras", CameraViewSet, basename="camera")
router.register("zones", ZoneViewSet, basename="zone")
router.register("ppe-rules", PPERuleViewSet, basename="ppe-rule")
router.register("videos", VideoFileViewSet, basename="video")
router.register("violations", ViolationViewSet, basename="violation")
router.register("summaries", CameraSummaryViewSet, basename="summary")
router.register("model-evaluations", ModelEvaluationViewSet, basename="model-evaluation")


urlpatterns = [
    path("stats/", StatsView.as_view(), name="stats"),
    path("stats/model-metrics/", ModelMetricsView.as_view(), name="model-metrics"),
    path("auth/me/", MeView.as_view(), name="me"),
    path("", include(router.urls)),
    path("recommendations/", RecommendationsView.as_view(), name="recommendations"),
]