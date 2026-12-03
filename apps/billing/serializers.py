from decimal import Decimal

from rest_framework import serializers

from apps.branches.models import Branch
from apps.medicines.models import Medicine

from .models import Invoice, InvoiceItem, InvoiceItemAllocation

MAX_LINES = 100


# ----------------------------------------------------------------------- input
class InvoiceItemInputSerializer(serializers.Serializer):
    medicine = serializers.PrimaryKeyRelatedField(queryset=Medicine.objects.filter(is_active=True))
    quantity = serializers.IntegerField(min_value=1, max_value=1_000_000)


class InvoiceCreateSerializer(serializers.Serializer):
    """Validates shape only. Totals are always computed server-side: any ``subtotal`` /
    ``total_amount`` the client sends is not a declared field and is ignored."""

    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.none())
    customer_name = serializers.CharField(max_length=200)
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    discount_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), default=Decimal("0.00")
    )
    tax_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), default=Decimal("0.00")
    )
    items = InvoiceItemInputSerializer(many=True, allow_empty=False, max_length=MAX_LINES)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            # Never trust a branch id from the body: only branches the caller may transact in
            # are valid, and anything else is indistinguishable from a non-existent id.
            self.fields["branch"].queryset = request.user.writable_branches()


class VoidSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


# ---------------------------------------------------------------------- output
class AllocationSerializer(serializers.ModelSerializer):
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    expiry_date = serializers.DateField(source="batch.expiry_date", read_only=True)

    class Meta:
        model = InvoiceItemAllocation
        fields = ["batch", "batch_number", "expiry_date", "quantity"]
        read_only_fields = fields


class InvoiceItemSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    medicine_sku = serializers.CharField(source="medicine.sku", read_only=True)
    allocations = AllocationSerializer(many=True, read_only=True)

    class Meta:
        model = InvoiceItem
        fields = [
            "id", "medicine", "medicine_name", "medicine_sku", "quantity",
            "unit_price", "line_total", "allocations",
        ]  # fmt: skip
        read_only_fields = fields


class InvoiceSerializer(serializers.ModelSerializer):
    """Needs ``select_related('branch', 'created_by')`` and
    ``prefetch_related('items__medicine', 'items__allocations__batch')`` (see the view)."""

    branch_code = serializers.CharField(source="branch.code", read_only=True)
    created_by_username = serializers.CharField(source="created_by.username", read_only=True)
    items = InvoiceItemSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = [
            "id", "invoice_number", "branch", "branch_code", "created_by", "created_by_username",
            "customer_name", "customer_phone", "subtotal", "discount_amount", "tax_amount",
            "total_amount", "status", "items", "voided_at", "voided_by", "void_reason",
            "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = fields
