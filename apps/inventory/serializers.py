from django.utils import timezone
from rest_framework import serializers

from apps.branches.models import Branch
from apps.medicines.models import Medicine

from .models import InventoryBatch, StockMovement


class BatchSerializer(serializers.ModelSerializer):
    """Read representation (``select_related('branch', 'medicine')`` in the view)."""

    branch_code = serializers.CharField(source="branch.code", read_only=True)
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    medicine_sku = serializers.CharField(source="medicine.sku", read_only=True)
    is_expired = serializers.SerializerMethodField()

    class Meta:
        model = InventoryBatch
        fields = [
            "id", "branch", "branch_code", "medicine", "medicine_name", "medicine_sku",
            "batch_number", "expiry_date", "is_expired", "quantity", "cost_price",
            "received_at", "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = fields

    def get_is_expired(self, obj) -> bool:
        return obj.expiry_date < timezone.localdate()


class BatchCreateSerializer(serializers.Serializer):
    """Validates input for receiving a new batch. Persistence happens in the service."""

    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.none())
    medicine = serializers.PrimaryKeyRelatedField(queryset=Medicine.objects.filter(is_active=True))
    batch_number = serializers.CharField(max_length=64)
    expiry_date = serializers.DateField()
    quantity = serializers.IntegerField(min_value=1)
    cost_price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0, default=0)
    received_at = serializers.DateTimeField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None and request.user.is_authenticated:
            # Never trust a branch id from the body: only branches the user may write to are
            # valid choices, and anything else is indistinguishable from a missing id.
            self.fields["branch"].queryset = request.user.writable_branches()

    def validate_batch_number(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value

    def validate_expiry_date(self, value):
        if value < timezone.localdate():
            raise serializers.ValidationError("Cannot receive stock that is already expired.")
        return value


class BatchUpdateSerializer(serializers.ModelSerializer):
    """PATCH: only expiry date and cost price are editable.

    ``quantity`` (and branch / medicine / batch number) are rejected so that every quantity
    change goes through ``adjust`` or a sale and the ledger stays complete.
    """

    class Meta:
        model = InventoryBatch
        fields = ["expiry_date", "cost_price"]

    def to_internal_value(self, data):
        forbidden = [
            f for f in ("quantity", "branch", "medicine", "batch_number") if f in data
        ]
        if forbidden:
            raise serializers.ValidationError(
                {
                    f: ["This field cannot be changed here. Use POST .../adjust/ for quantities."
                        if f == "quantity" else "This field cannot be changed."]
                    for f in forbidden
                }
            )
        return super().to_internal_value(data)


class AdjustSerializer(serializers.Serializer):
    quantity_change = serializers.IntegerField(help_text="Signed delta; must not be 0.")
    reason = serializers.CharField(max_length=255)

    def validate_quantity_change(self, value):
        if value == 0:
            raise serializers.ValidationError("quantity_change must not be 0.")
        return value

    def validate_reason(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("This field may not be blank.")
        return value


class StockMovementSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.name", read_only=True)
    branch_code = serializers.CharField(source="branch.code", read_only=True)
    batch_number = serializers.CharField(source="batch.batch_number", read_only=True)
    created_by_username = serializers.CharField(source="created_by.username", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id", "batch", "batch_number", "branch", "branch_code", "medicine", "medicine_name",
            "movement_type", "quantity_change", "quantity_before", "quantity_after", "reason",
            "created_by", "created_by_username", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class AdjustResponseSerializer(serializers.Serializer):
    batch = BatchSerializer()
    movement = StockMovementSerializer()
