from django.contrib import admin

from .models import InventoryBatch, StockMovement


@admin.register(InventoryBatch)
class InventoryBatchAdmin(admin.ModelAdmin):
    list_display = ("batch_number", "branch", "medicine", "quantity", "expiry_date")
    list_filter = ("branch", "expiry_date")
    search_fields = ("batch_number", "medicine__name", "medicine__sku")
    list_select_related = ("branch", "medicine")
    # Quantity changes must go through the services so the ledger stays complete.
    readonly_fields = ("quantity",)


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    """Read-only view of the append-only ledger."""

    list_display = ("created_at", "movement_type", "branch", "medicine", "quantity_change", "quantity_after")
    list_filter = ("movement_type", "branch")
    list_select_related = ("branch", "medicine")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
