from django.utils import timezone
from django_filters import rest_framework as filters

from .models import InventoryBatch, StockMovement


class BatchFilter(filters.FilterSet):
    expired = filters.BooleanFilter(method="filter_expired", help_text="true: expiry date in the past.")
    in_stock = filters.BooleanFilter(method="filter_in_stock", help_text="true: quantity > 0.")

    class Meta:
        model = InventoryBatch
        fields = ["branch", "medicine"]

    def filter_expired(self, queryset, name, value):
        today = timezone.localdate()
        return queryset.filter(expiry_date__lt=today) if value else queryset.filter(expiry_date__gte=today)

    def filter_in_stock(self, queryset, name, value):
        return queryset.filter(quantity__gt=0) if value else queryset.filter(quantity=0)


class MovementFilter(filters.FilterSet):
    date_from = filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = StockMovement
        fields = ["branch", "medicine", "batch", "movement_type"]
