from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "email", "is_exam_admin", "is_staff", "is_active")
    list_filter = ("is_exam_admin", "is_staff", "is_superuser", "is_active")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("SQL Arena Permissions", {"fields": ("is_exam_admin",)}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        ("SQL Arena Permissions", {"fields": ("is_exam_admin",)}),
    )
