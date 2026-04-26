"""
URL configuration for backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from api.views import (
    POIViewSet,
    RouteViewSet,
    health,
    GeocodeSearchView,
    GeocodeReverseView,
)
from api.views_suggest import suggest_routes
from api.views_multimodal_suggest import MultiModalSuggestView

# Authentication views
from api.views_auth import (
    register,
    logout,
    get_current_user,
    update_profile,
    change_password,
    claim_anonymous_routes,
)

# History views
from api.views_history import (
    route_history_list,
    route_history_detail,
    route_history_clear,
    saved_routes_list,
    saved_route_detail,
    saved_routes_clear,
)

# Discovery views
from api.views_discovery import (
    DiscoveryView,
    ThemeRoutesView,
    POISearchView,
)


router = DefaultRouter()
router.register(r"pois", POIViewSet, basename="poi")
# removed: router.register(r"routes", RouteViewSet, basename="route")

urlpatterns = [
    path("api/auth/register/", register, name="register"),
    path("api/auth/login/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
    path("api/auth/logout/", logout, name="logout"),
    path("api/auth/me/", get_current_user, name="current_user"),
    path("api/auth/profile/", update_profile, name="update_profile"),
    path("api/auth/change-password/", change_password, name="change_password"),
    path("api/auth/claim-routes/", claim_anonymous_routes, name="claim_routes"),
    path("api/routes/history/", route_history_list, name="route_history_list"),
    path(
        "api/routes/history/<int:pk>/",
        route_history_detail,
        name="route_history_detail",
    ),
    path("api/routes/history/clear/", route_history_clear, name="route_history_clear"),
    path("api/routes/saved/", saved_routes_list, name="saved_routes_list"),
    path("api/routes/saved/<int:pk>/", saved_route_detail, name="saved_route_detail"),
    path("api/routes/saved/clear/", saved_routes_clear, name="saved_routes_clear"),
    path("api/routes/suggest/", suggest_routes),
    path("api/routes/multimodal-suggest/", MultiModalSuggestView.as_view()),
    path("api/routes/discover/", DiscoveryView.as_view(), name="discovery"),
    path("api/routes/themes/", ThemeRoutesView.as_view(), name="theme_routes"),
    path("api/pois/search/", POISearchView.as_view(), name="poi_search"),
    path("api/health/", health),
    path("api/", include(router.urls)),
    path("api/geocode/search/", GeocodeSearchView.as_view()),
    path("api/geocode/reverse/", GeocodeReverseView.as_view()),
    path("pois/", include("pois.urls")),
    path("api/transit/", include("transit.urls")),
]
