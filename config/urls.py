"""Root URL configuration for SQL Arena."""
from django.contrib import admin
from django.urls import include, path

from .views import health_check

urlpatterns = [
    path("healthz/", health_check, name="health_check"),
    path("superadmin/", admin.site.urls),
    path("", include("apps.accounts.urls")),
    path("", include("apps.attempts.urls")),
    path("admin/", include("apps.exams.urls")),
]
