from django.conf import settings
from django.db import models

from apps.branches.models import Branch
from apps.core.models import TimeStampedModel
from apps.medicines.models import Medicine


class InvoiceCounter(models.Model):
    """Per-branch, per-day sequence for invoice numbers.

    Incremented under ``select_for_update`` inside the invoice transaction, so numbers are
    unique under concurrency and gap-free (a rolled-back sale rolls its number back too).
    """

    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="invoice_counters")
    date = models.DateField()
    last_value = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["branch", "date"], name="uniq_invoice_counter_branch_date"),
        ]

    def __str__(self):
        return f"{self.branch_id}/{self.date}: {self.last_value}"


class Invoice(TimeStampedModel):
    class Status(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        VOID = "VOID", "Void"

    invoice_number = models.CharField(max_length=40, unique=True)
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="invoices")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices"
    )
    customer_name = models.CharField(max_length=200)
    customer_phone = models.CharField(max_length=30, blank=True)

    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.COMPLETED)

    idempotency_key = models.CharField(max_length=255, null=True, blank=True)
    request_fingerprint = models.CharField(
        max_length=64, blank=True, help_text="SHA-256 of the normalised request, for replay checks."
    )

    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="voided_invoices",
    )
    void_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["created_by", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_invoice_idempotency_per_user",
            ),
            models.CheckConstraint(
                condition=models.Q(subtotal__gte=0), name="invoice_subtotal_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(discount_amount__gte=0), name="invoice_discount_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(tax_amount__gte=0), name="invoice_tax_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(total_amount__gte=0), name="invoice_total_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    total_amount=models.F("subtotal") - models.F("discount_amount") + models.F("tax_amount")
                ),
                name="invoice_total_consistent",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["COMPLETED", "VOID"]), name="invoice_status_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(status="COMPLETED") | models.Q(voided_at__isnull=False),
                name="invoice_void_has_timestamp",
            ),
        ]
        indexes = [
            models.Index(fields=["branch", "-created_at"], name="invoice_branch_created_idx"),
            models.Index(fields=["created_by", "-created_at"], name="invoice_user_created_idx"),
        ]

    def __str__(self):
        return self.invoice_number


class InvoiceItem(TimeStampedModel):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")
    medicine = models.ForeignKey(Medicine, on_delete=models.PROTECT, related_name="invoice_items")
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, help_text="Selling price snapshot at sale time."
    )
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice", "medicine"], name="uniq_invoice_item_medicine"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="invoice_item_quantity_positive"),
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0), name="invoice_item_unit_price_non_negative"
            ),
            models.CheckConstraint(
                condition=models.Q(line_total=models.F("unit_price") * models.F("quantity")),
                name="invoice_item_line_total_consistent",
            ),
        ]

    def __str__(self):
        return f"{self.invoice_id}: {self.medicine_id} x{self.quantity}"


class InvoiceItemAllocation(TimeStampedModel):
    """Exactly which batch(es) an invoice line was drawn from, so voids and audits are exact."""

    invoice_item = models.ForeignKey(InvoiceItem, on_delete=models.CASCADE, related_name="allocations")
    batch = models.ForeignKey(
        "inventory.InventoryBatch", on_delete=models.PROTECT, related_name="allocations"
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["invoice_item", "batch"], name="uniq_allocation_item_batch"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="allocation_quantity_positive"),
        ]

    def __str__(self):
        return f"item {self.invoice_item_id} <- batch {self.batch_id} x{self.quantity}"
