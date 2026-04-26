"""
Transit URL Configuration
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from transit import views

# Create router and register viewsets
router = DefaultRouter()
router.register(r"agencies", views.TransitAgencyViewSet, basename="transit-agency")
router.register(r"stops", views.TransitStopViewSet, basename="transit-stop")
router.register(r"routes", views.TransitRouteViewSet, basename="transit-route")
router.register(
    r"transfers", views.TransferConnectionViewSet, basename="transit-transfer"
)

urlpatterns = [
    # ViewSet routes
    path("", include(router.urls)),
    # Custom endpoints
    path(
        "stops-along-route/",
        views.StopsAlongRouteView.as_view(),
        name="stops-along-route",
    ),
    path(
        "route/",  # NEW
        views.TransitRouteView.as_view(),
        name="transit-route",
    ),
    # Multi-modal endpoint (coordinates → full journey with walking legs)
    path(
        "multimodal/",
        views.MultimodalRouteView.as_view(),
        name="multimodal-route",
    ),
]
