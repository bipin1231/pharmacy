from django.db import models

from apps.core.models import TimeStampedModel


class Category(TimeStampedModel):
    name = models.CharField(max_length=120, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "categories"

    def __str__(self):
        return self.name


class Medicine(TimeStampedModel):
    """Global catalogue entry.

    A medicine has no quantity or expiry of its own: stock lives in per-branch
    ``InventoryBatch`` rows. The API exposes ``total_quantity`` and ``nearest_expiry`` as
    annotated, read-only aggregates over the caller's authorised branches.
    """

    name = models.CharField(max_length=200)
    generic_name = models.CharField(max_length=200, blank=True)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="medicines")
    sku = models.CharField(max_length=64, unique=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, help_text="Selling price.")
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, help_text="False = soft-deleted.")

    class Meta:
        ordering = ["name", "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(price__gte=0), name="medicine_price_non_negative"),
        ]
        indexes = [models.Index(fields=["name"], name="medicine_name_idx")]

    def __str__(self):
        return f"{self.name} ({self.sku})"
