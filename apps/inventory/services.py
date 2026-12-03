"""Inventory business logic. Every quantity change goes through here (or billing) so the
ledger is always complete and quantities can never silently diverge from it."""

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.core.exceptions import (
    BusinessValidationError,
    DuplicateBatchError,
    InsufficientStockError,
)
from apps.medicines.models import Medicine

from .models import InventoryBatch, StockMovement

UNIQUE_BATCH_CONSTRAINT = "uniq_batch_per_branch_medicine"
NON_NEGATIVE_CONSTRAINT = "batch_quantity_non_negative"


def constraint_name(exc):
    """Name of the violated DB constraint behind an IntegrityError (PostgreSQL), if known."""
    diag = getattr(exc.__cause__, "diag", None)
    return getattr(diag, "constraint_name", None)


def ensure_branch_writable(user, branch_id):
    """Defence in depth: services never trust that the caller already scoped the branch."""
    if not user.writable_branches().filter(pk=branch_id).exists():
        raise PermissionDenied("You cannot transact in this branch.")


def record_movement(*, batch, movement_type, quantity_change, quantity_before, user, reason="", **extra):
    """Build (do not save) a ledger row for a change already applied to ``batch``."""
    return StockMovement(
        batch=batch,
        branch_id=batch.branch_id,
        medicine_id=batch.medicine_id,
        movement_type=movement_type,
        quantity_change=quantity_change,
        quantity_before=quantity_before,
        quantity_after=quantity_before + quantity_change,
        reason=reason,
        created_by=user,
        **extra,
    )


@transaction.atomic
def receive_batch(
    *, user, branch, medicine, batch_number, expiry_date, quantity, cost_price=0, received_at=None
):
    """Add a new stock lot to a branch and write the PURCHASE ledger entry."""
    ensure_branch_writable(user, branch.pk)
    batch_number = (batch_number or "").strip()
    if not batch_number:
        raise BusinessValidationError("batch_number is required.", code="batch_number_required")
    if quantity is None or quantity <= 0:
        raise BusinessValidationError("quantity must be a positive integer.", code="invalid_quantity")
    if expiry_date < timezone.localdate():
        raise BusinessValidationError("Cannot receive stock that is already expired.", code="expired_stock")
    if not Medicine.objects.filter(pk=medicine.pk, is_active=True).exists():
        raise BusinessValidationError("Medicine is inactive.", code="inactive_medicine")

    try:
        with transaction.atomic():  # savepoint: a unique violation must not poison the outer txn
            batch = InventoryBatch.objects.create(
                branch=branch,
                medicine=medicine,
                batch_number=batch_number,
                expiry_date=expiry_date,
                quantity=quantity,
                cost_price=cost_price,
                received_at=received_at or timezone.now(),
            )
    except IntegrityError as exc:
        if constraint_name(exc) == UNIQUE_BATCH_CONSTRAINT:
            raise DuplicateBatchError(
                details={"branch": branch.pk, "medicine": medicine.pk, "batch_number": batch_number}
            )
        raise

    record_movement(
        batch=batch,
        movement_type=StockMovement.MovementType.PURCHASE,
        quantity_change=quantity,
        quantity_before=0,
        user=user,
        reason="Stock received",
    ).save()
    return batch


@transaction.atomic
def adjust_stock(*, user, batch, quantity_change, reason):
    """Apply a signed correction to a batch under a row lock and write an ADJUSTMENT entry.

    Raises ``InsufficientStockError`` (409) if the adjustment would push the batch below zero.
    """
    if not isinstance(quantity_change, int) or isinstance(quantity_change, bool) or quantity_change == 0:
        raise BusinessValidationError("quantity_change must be a non-zero integer.", code="invalid_quantity")
    reason = (reason or "").strip()
    if not reason:
        raise BusinessValidationError("A reason is required for stock adjustments.", code="reason_required")

    # Re-read under a lock so concurrent adjustments/sales serialise on this row.
    locked = InventoryBatch.objects.select_for_update().filter(pk=batch.pk).first()
    if locked is None:
        raise NotFound("Batch not found.")
    ensure_branch_writable(user, locked.branch_id)

    before = locked.quantity
    after = before + quantity_change
    if after < 0:
        raise InsufficientStockError(
            "Adjustment would make the batch quantity negative.",
            details={"batch": locked.pk, "available": before, "requested_change": quantity_change},
        )

    locked.quantity = after
    try:
        with transaction.atomic():
            locked.save(update_fields=["quantity", "updated_at"])
    except IntegrityError as exc:  # DB CheckConstraint backstop
        if constraint_name(exc) == NON_NEGATIVE_CONSTRAINT:
            raise InsufficientStockError(
                "Adjustment would make the batch quantity negative.",
                details={"batch": locked.pk, "requested_change": quantity_change},
            )
        raise

    movement = record_movement(
        batch=locked,
        movement_type=StockMovement.MovementType.ADJUSTMENT,
        quantity_change=quantity_change,
        quantity_before=before,
        user=user,
        reason=reason,
    )
    movement.save()
    return locked, movement
