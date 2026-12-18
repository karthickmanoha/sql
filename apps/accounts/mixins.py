"""Reusable authorization mixins and decorators for admin views."""
from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .services import is_exam_admin


def admin_required(view_func):
    """Ensure the user is logged in and authorized as an exam admin."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_exam_admin(request.user):
            raise PermissionDenied("Administrator privileges are required.")
        return view_func(request, *args, **kwargs)

    return _wrapped


class AdminRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Class-based view mixin requiring authenticated exam admin access."""

    raise_exception = False

    def test_func(self) -> bool:
        return is_exam_admin(self.request.user)

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            raise PermissionDenied("Administrator privileges are required.")
        return super().handle_no_permission()
