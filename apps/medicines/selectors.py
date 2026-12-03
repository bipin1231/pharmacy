"""Read-side query helpers for medicines."""

from django.db.models import IntegerField, Min, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import Medicine


def medicines_with_stock(user, queryset=None):
    """Annotate ``total_quantity`` / ``nearest_expiry`` over the user's authorised branches.

    Only *sellable* stock counts: batches that still have units and have not expired.
    A medicine with no sellable stock gets ``total_quantity = 0`` and ``nearest_expiry = None``.
    Both aggregates run over a single reverse join (``batches``), so there is no row
    multiplication and no per-row queries.
    """
    if queryset is None:
        queryset = Medicine.objects.all()
    sellable = Q(batches__quantity__gt=0, batches__expiry_date__gte=timezone.localdate())
    if not user.is_super_admin:
        sellable &= Q(batches__branch__in=user.readable_branches())
    return queryset.select_related("category").annotate(
        total_quantity=Coalesce(
            Sum("batches__quantity", filter=sellable), 0, output_field=IntegerField()
        ),
        nearest_expiry=Min("batches__expiry_date", filter=sellable),
    )
