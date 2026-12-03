import datetime

from django.utils import timezone
from django_filters import rest_framework as filters

from .models import Medicine

LOW_STOCK_THRESHOLD = 10


class MedicineFilter(filters.FilterSet):
    # NB: use the rest_framework BooleanFilter so `?low_stock=true` (lower-case) is parsed.
    low_stock = filters.BooleanFilter(
        method="filter_low_stock",
        help_text=f"true: sellable stock <= {LOW_STOCK_THRESHOLD} units across your branches.",
    )
    expiring_within_days = filters.NumberFilter(
        method="filter_expiring",
        min_value=0,
        help_text="Medicines with sellable stock expiring within N days (expired stock excluded).",
    )

    class Meta:
        model = Medicine
        fields = ["category", "is_active"]

    def filter_low_stock(self, queryset, name, value):
        if value:
            return queryset.filter(total_quantity__lte=LOW_STOCK_THRESHOLD)
        return queryset.filter(total_quantity__gt=LOW_STOCK_THRESHOLD)

    def filter_expiring(self, queryset, name, value):
        limit = timezone.localdate() + datetime.timedelta(days=int(value))
        return queryset.filter(nearest_expiry__isnull=False, nearest_expiry__lte=limit)
