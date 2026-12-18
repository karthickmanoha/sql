from django.contrib import messages
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.views.generic import TemplateView

from .forms import AdminLoginForm
from .services import is_exam_admin


class HomeView(TemplateView):
    """Public landing page for SQL Arena."""

    template_name = "accounts/home.html"


class AdminLoginView(LoginView):
    """Login view for SQL Arena administrators."""

    template_name = "accounts/login.html"
    authentication_form = AdminLoginForm
    redirect_authenticated_user = True

    def get_success_url(self) -> str:
        return str(reverse_lazy("exams:dashboard"))

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not is_exam_admin(request.user):
            messages.error(request, "Your account does not have admin access.")
            return redirect("accounts:home")
        return super().dispatch(request, *args, **kwargs)


class AdminLogoutView(LogoutView):
    """Log out the current administrator (POST-only for CSRF protection)."""

    next_page = reverse_lazy("accounts:login")
