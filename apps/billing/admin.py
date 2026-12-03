from django.contrib import admin

from .models import Invoice, InvoiceItem, InvoiceItemAllocation


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0
    can_delete = False
    readonly_fields = ("medicine", "quantity", "unit_price", "line_total")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    """Read-only: invoices are created and voided through the API/services so stock and the
    ledger stay consistent."""

    list_display = ("invoice_number", "branch", "created_by", "total_amount", "status", "created_at")
    list_filter = ("status", "branch")
    search_fields = ("invoice_number", "customer_name")
    list_select_related = ("branch", "created_by")
    inlines = [InvoiceItemInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceItemAllocation)
class InvoiceItemAllocationAdmin(admin.ModelAdmin):
    list_display = ("invoice_item", "batch", "quantity")
    list_select_related = ("invoice_item", "batch")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
