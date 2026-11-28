"""URL configuration. The reverse proxy routes /api/* and /internal/* here."""

from django.contrib import admin
from django.urls import include, path

from intentguard.api.v1 import api as api_v1

urlpatterns = [
    path("internal/admin/", admin.site.urls),
    path("api/v1/", api_v1.urls),
    path("api/auth/", include("allauth.headless.urls")),
    path("api/auth/accounts/", include("allauth.urls")),
]
