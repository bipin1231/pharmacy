from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("username", "email", "role", "is_active", "created_at")
    list_filter = ("role", "is_active")
    filter_horizontal = ("branches", "groups", "user_permissions")
    fieldsets = DjangoUserAdmin.fieldsets + (("Pharmacy", {"fields": ("role", "branches")}),)
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Pharmacy", {"fields": ("role", "branches")}),
    )
