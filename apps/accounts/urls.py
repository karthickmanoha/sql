from django.urls import path

from .views import (
    AdminLoginView,
    AdminLogoutView,
    HomeView,
)

app_name = "accounts"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("admin/login/", AdminLoginView.as_view(), name="login"),
    path("admin/logout/", AdminLogoutView.as_view(), name="logout"),
]
