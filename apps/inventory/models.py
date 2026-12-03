from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.branches.models import Branch
from apps.core.models import TimeStampedModel
from apps.medicines.models import Medicine


class InventoryBatch(TimeStampedModel):
    """A branch-specific stock lot. The single source of truth for on-hand quantity.

    ``quantity`` is never edited directly: it only changes through
    ``inventory.services.adjust_stock`` / ``receive_batch`` and billing, each of which
    writes a ``StockMovement`` in the same transaction.
    """

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="batches")
    medicine = models.ForeignKey(Medicine, on_delete=models.PROTECT, related_name="batches")
    batch_number = models.CharField(max_length=64)
    expiry_date = models.DateField()
    quantity = models.IntegerField(default=0)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["expiry_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "medicine", "batch_number"],
                name="uniq_batch_per_branch_medicine",
            ),
            # DB-level backstop: stock can never go negative even if application code is wrong.
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0), name="batch_quantity_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(cost_price__gte=0), name="batch_cost_price_non_negative"
            ),
        ]
        indexes = [
            models.Index(
                fields=["branch", "medicine", "expiry_date"], name="inv_batch_branch_med_exp_idx"
            ),
        ]

    def __str__(self):
        return f"{self.medicine_id}/{self.batch_number}@{self.branch_id} x{self.quantity}"


class LedgerImmutableError(RuntimeError):
    """Raised on any attempt to modify or delete a StockMovement."""


class StockMovementQuerySet(models.QuerySet):
    """Blocks bulk mutation paths. (Row-level UPDATE/DELETE is also blocked by a DB trigger.)"""

    def update(self, **kwargs):
        raise LedgerImmutableError("StockMovement rows are append-only.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise LedgerImmutableError("StockMovement rows are append-only.")

    def delete(self):
        raise LedgerImmutableError("StockMovement rows are append-only.")


class StockMovement(models.Model):
    """Append-only stock ledger. One row per change to a batch quantity.

    Only ``created_at`` is stored: rows never change, so an ``updated_at`` would be dead data.
    """

    class MovementType(models.TextChoices):
        PURCHASE = "PURCHASE", "Purchase"
        ADJUSTMENT = "ADJUSTMENT", "Adjustment"
        SALE = "SALE", "Sale"
        VOID_RETURN = "VOID_RETURN", "Void return"

    batch = models.ForeignKey(InventoryBatch, on_delete=models.PROTECT, related_name="movements")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="stock_movements")
    medicine = models.ForeignKey(
        Medicine, on_delete=models.PROTECT, related_name="stock_movements"
    )
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity_change = models.IntegerField(help_text="Signed delta applied to the batch.")
    quantity_before = models.IntegerField()
    quantity_after = models.IntegerField()
    reason = models.CharField(max_length=255, blank=True)
    invoice_item = models.ForeignKey(
        "billing.InvoiceItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stock_movements",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="stock_movements"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = StockMovementQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(movement_type__in=["PURCHASE", "ADJUSTMENT", "SALE", "VOID_RETURN"]),
                name="movement_type_valid",
            ),
            models.CheckConstraint(condition=~models.Q(quantity_change=0), name="movement_change_non_zero"),
            models.CheckConstraint(condition=models.Q(quantity_after__gte=0), name="movement_after_non_negative"),
            models.CheckConstraint(
                condition=models.Q(quantity_after=models.F("quantity_before") + models.F("quantity_change")),
                name="movement_before_after_consistent",
            ),
            # DB-level guard against deducting the same invoice line from the same batch twice.
            models.UniqueConstraint(
                fields=["invoice_item", "batch"],
                condition=models.Q(movement_type="SALE"),
                name="uniq_sale_movement_per_item_batch",
            ),
            # ...and against restoring it twice (double void).
            models.UniqueConstraint(
                fields=["invoice_item", "batch"],
                condition=models.Q(movement_type="VOID_RETURN"),
                name="uniq_void_movement_per_item_batch",
            ),
            models.CheckConstraint(
                condition=~models.Q(movement_type__in=["SALE", "VOID_RETURN"])
                | models.Q(invoice_item__isnull=False),
                name="movement_sale_requires_invoice_item",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "medicine", "-created_at"], name="mov_branch_med_created_idx"),
        ]

    def __str__(self):
        return f"{self.movement_type} {self.quantity_change:+d} on batch {self.batch_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LedgerImmutableError("StockMovement rows are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise LedgerImmutableError("StockMovement rows are append-only.")
