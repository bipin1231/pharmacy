from rest_framework import serializers

from .models import Category, Medicine


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class MedicineSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    total_quantity = serializers.IntegerField(
        read_only=True,
        help_text="Sellable units summed across the caller's authorised branches.",
    )
    nearest_expiry = serializers.DateField(
        read_only=True,
        help_text="Earliest expiry among sellable batches in the caller's authorised branches.",
    )

    class Meta:
        model = Medicine
        fields = [
            "id", "name", "generic_name", "category", "category_name", "sku", "price",
            "description", "is_active", "total_quantity", "nearest_expiry",
            "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_sku(self, value):
        return value.strip()
