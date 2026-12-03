from django.contrib import admin

from .models import Category, Medicine


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")
    search_fields = ("name",)


@admin.register(Medicine)
class MedicineAdmin(admin.ModelAdmin):
    list_display = ("sku", "name", "category", "price", "is_active")
    list_filter = ("is_active", "category")
    search_fields = ("name", "generic_name", "sku")
    list_select_related = ("category",)
