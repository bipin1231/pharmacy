"""Billing business logic: atomic invoice creation with FEFO allocation, and void.

Concurrency design
------------------
* Every transaction that locks several batches uses ONE global order
  ``(medicine_id, expiry_date, id)``, so two sales (or a sale and a void) can never wait on
  each other in a cycle -> no deadlocks.
* Lock order is always: advisory idempotency lock -> invoice row (void only) -> batch rows
  -> invoice counter row. The counter is taken last so it is held for the shortest time.
* Rows are locked with ``SELECT ... FOR UPDATE`` *before* quantities are read. Under READ
  COMMITTED, PostgreSQL re-evaluates the ``quantity > 0`` filter on rows another
  transaction changed while we waited, so we always allocate from fresh data.
* DB constraints are the backstop: ``quantity >= 0``, one SALE movement per
  (invoice item, batch), one VOID_RETURN per (invoice item, batch), unique idempotency key.
"""

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.core.exceptions import (
    BusinessValidationError,
    IdempotencyConflictError,
    InsufficientStockError,
    InvoiceStateError,
)
from apps.inventory.models import InventoryBatch, StockMovement
from apps.inventory.services import constraint_name, ensure_branch_writable, record_movement
from apps.medicines.models import Medicine

from .models import Invoice, InvoiceCounter, InvoiceItem, InvoiceItemAllocation

CENT = Decimal("0.01")
MAX_LINES = 100
MAX_KEY_LENGTH = 255
IDEMPOTENCY_CONSTRAINT = "uniq_invoice_idempotency_per_user"


def money(value) -> Decimal:
    """Quantise to 2 dp with ROUND_HALF_UP. Never goes through float."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def lock_order_key(batch):
    """The single global lock/allocation order for batches (FEFO within a medicine)."""
    return (batch.medicine_id, batch.expiry_date, batch.pk)


# --------------------------------------------------------------------------- helpers
def merge_lines(items):
    """Merge duplicate medicine lines -> ``{medicine_id: total_quantity}``."""
    merged = {}
    for line in items or []:
        medicine = line["medicine"]
        medicine_id = getattr(medicine, "pk", medicine)
        quantity = line["quantity"]
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            raise BusinessValidationError("Quantities must be positive integers.", code="invalid_quantity")
        merged[medicine_id] = merged.get(medicine_id, 0) + quantity
    if not merged:
        raise BusinessValidationError("An invoice needs at least one item.", code="empty_invoice")
    if len(merged) > MAX_LINES:
        raise BusinessValidationError(
            f"An invoice can have at most {MAX_LINES} distinct items.", code="too_many_items"
        )
    return merged


def request_fingerprint(branch_id, data, merged):
    """Stable hash of what the client asked for, to tell a true replay from key reuse."""
    payload = {
        "branch": branch_id,
        "customer_name": (data.get("customer_name") or "").strip(),
        "customer_phone": (data.get("customer_phone") or "").strip(),
        "discount": str(money(data.get("discount_amount") or 0)),
        "tax": str(money(data.get("tax_amount") or 0)),
        "items": sorted(merged.items()),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _advisory_lock(user_id, key):
    """Serialise concurrent requests that share an idempotency key (released at txn end).

    Without this, a duplicate request that arrives while the first is still running would
    wait on the batch locks, then fail with "insufficient stock" instead of replaying.
    """
    digest = hashlib.sha256(f"invoice-idempotency:{user_id}:{key}".encode()).digest()
    lock_id = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock_id])


def _find_replay(user, key, fingerprint):
    existing = Invoice.objects.filter(created_by=user, idempotency_key=key).first()
    if existing is None:
        return None
    if existing.request_fingerprint and existing.request_fingerprint != fingerprint:
        raise IdempotencyConflictError(
            "This Idempotency-Key was already used with a different request body.",
            details={"invoice_number": existing.invoice_number},
        )
    return existing


def next_invoice_number(branch, today):
    """``{BRANCH_CODE}-{YYYYMMDD}-{seq}`` from a locked per-branch/day counter row.

    ``ON CONFLICT DO NOTHING`` creates the row race-free; ``FOR UPDATE`` then serialises the
    increment. Because it runs inside the invoice transaction, a rolled-back sale also
    rolls the number back (no gaps). Never ``count() + 1``.
    """
    InvoiceCounter.objects.bulk_create(
        [InvoiceCounter(branch=branch, date=today)], ignore_conflicts=True
    )
    counter = InvoiceCounter.objects.select_for_update().get(branch=branch, date=today)
    counter.last_value += 1
    counter.save(update_fields=["last_value"])
    return f"{branch.code}-{today:%Y%m%d}-{counter.last_value:04d}"


def allocate_fefo(merged, batches):
    """Pick batches first-expiry-first-out. ``batches`` must already be in lock order.

    Returns ``{medicine_id: [(batch, quantity), ...]}`` or raises ``InsufficientStockError``
    listing every short item.
    """
    by_medicine = {}
    for batch in batches:
        by_medicine.setdefault(batch.medicine_id, []).append(batch)

    plan, shortages = {}, []
    for medicine_id, needed in merged.items():
        available_batches = by_medicine.get(medicine_id, [])
        available = sum(b.quantity for b in available_batches)
        if available < needed:
            shortages.append({"medicine": medicine_id, "requested": needed, "available": available})
            continue
        remaining, picks = needed, []
        for batch in available_batches:
            if remaining == 0:
                break
            take = min(batch.quantity, remaining)
            picks.append((batch, take))
            remaining -= take
        plan[medicine_id] = picks

    if shortages:
        raise InsufficientStockError(
            "Insufficient stock for one or more items.", details={"items": shortages}
        )
    return plan


def compute_totals(medicines, merged, discount_amount, tax_amount):
    """Server-side totals (client-sent totals are never read). Returns (lines, totals)."""
    lines, subtotal = [], Decimal("0.00")
    for medicine_id in sorted(merged):
        quantity = merged[medicine_id]
        unit_price = money(medicines[medicine_id].price)
        line_total = money(unit_price * quantity)
        subtotal += line_total
        lines.append((medicine_id, quantity, unit_price, line_total))

    subtotal = money(subtotal)
    discount = money(discount_amount or 0)
    tax = money(tax_amount or 0)
    if discount < 0 or tax < 0:
        raise BusinessValidationError("Discount and tax cannot be negative.", code="negative_amount")
    if discount > subtotal:
        raise BusinessValidationError(
            "Discount cannot exceed the subtotal.",
            code="discount_exceeds_subtotal",
            details={"subtotal": str(subtotal), "discount_amount": str(discount)},
        )
    total = money(subtotal - discount + tax)
    return lines, {"subtotal": subtotal, "discount": discount, "tax": tax, "total": total}


# ------------------------------------------------------------------------ create
def _create_invoice_atomic(user, data, merged, fingerprint, key):
    branch = data["branch"]

    if key:
        _advisory_lock(user.pk, key)
        replay = _find_replay(user, key, fingerprint)  # re-check now that we hold the lock
        if replay is not None:
            return replay, False

    today = timezone.localdate()
    medicine_ids = sorted(merged)

    medicines = {m.pk: m for m in Medicine.objects.filter(pk__in=medicine_ids)}
    unknown = [pk for pk in medicine_ids if pk not in medicines]
    inactive = [pk for pk, m in medicines.items() if not m.is_active]
    if unknown or inactive:
        raise BusinessValidationError(
            "One or more medicines do not exist or are inactive.",
            code="invalid_medicine",
            details={"unknown": unknown, "inactive": inactive},
        )

    # Pure-input errors (400) are raised before we take any stock locks.
    lines, totals = compute_totals(
        medicines, merged, data.get("discount_amount"), data.get("tax_amount")
    )

    # Lock inventory rows in the global order, then allocate FEFO from the locked rows.
    batches = list(
        InventoryBatch.objects.select_for_update()
        .filter(
            branch=branch,
            medicine_id__in=medicine_ids,
            quantity__gt=0,
            expiry_date__gte=today,
        )
        .order_by("medicine_id", "expiry_date", "id")
    )
    batches.sort(key=lock_order_key)  # defensive: re-checked rows may surface out of order
    plan = allocate_fefo(merged, batches)

    invoice = Invoice.objects.create(
        invoice_number=next_invoice_number(branch, today),
        branch=branch,
        created_by=user,
        customer_name=(data.get("customer_name") or "").strip(),
        customer_phone=(data.get("customer_phone") or "").strip(),
        subtotal=totals["subtotal"],
        discount_amount=totals["discount"],
        tax_amount=totals["tax"],
        total_amount=totals["total"],
        status=Invoice.Status.COMPLETED,
        idempotency_key=key,
        request_fingerprint=fingerprint,
    )

    items = InvoiceItem.objects.bulk_create(
        [
            InvoiceItem(
                invoice=invoice,
                medicine=medicines[medicine_id],
                quantity=quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
            for medicine_id, quantity, unit_price, line_total in lines
        ]
    )

    allocations, movements = [], []
    for item in items:
        for batch, take in plan[item.medicine_id]:
            before = batch.quantity
            batch.quantity = before - take
            batch.save(update_fields=["quantity", "updated_at"])
            allocations.append(InvoiceItemAllocation(invoice_item=item, batch=batch, quantity=take))
            movements.append(
                record_movement(
                    batch=batch,
                    movement_type=StockMovement.MovementType.SALE,
                    quantity_change=-take,
                    quantity_before=before,
                    user=user,
                    reason=f"Sale {invoice.invoice_number}",
                    invoice_item=item,
                )
            )
    InvoiceItemAllocation.objects.bulk_create(allocations)
    StockMovement.objects.bulk_create(movements)
    return invoice, True


def create_invoice(user, validated_data, idempotency_key=None):
    """Create an invoice atomically. Returns ``(invoice, created)``.

    ``created`` is False when ``idempotency_key`` replays an earlier identical request; in
    that case no stock is touched. Raises ``InsufficientStockError`` (409) if any line
    cannot be fully served; the transaction then rolls back and nothing is persisted.
    """
    branch = validated_data["branch"]
    ensure_branch_writable(user, branch.pk)

    key = (idempotency_key or "").strip() or None
    if key and len(key) > MAX_KEY_LENGTH:
        raise BusinessValidationError(
            f"Idempotency-Key must be at most {MAX_KEY_LENGTH} characters.", code="invalid_idempotency_key"
        )

    merged = merge_lines(validated_data.get("items"))
    fingerprint = request_fingerprint(branch.pk, validated_data, merged)

    if key:  # fast path: no transaction needed to replay
        replay = _find_replay(user, key, fingerprint)
        if replay is not None:
            return replay, False

    try:
        with transaction.atomic():
            return _create_invoice_atomic(user, validated_data, merged, fingerprint, key)
    except IntegrityError as exc:
        # Last-resort backstop: the unique constraint fired despite the advisory lock.
        if key and constraint_name(exc) == IDEMPOTENCY_CONSTRAINT:
            replay = _find_replay(user, key, fingerprint)
            if replay is not None:
                return replay, False
        raise


# --------------------------------------------------------------------------- void
def void_invoice(user, invoice, reason=""):
    """Void an invoice and restore stock to the exact batches it was drawn from.

    The invoice row is locked first, so two concurrent voids serialise and the loser sees
    ``VOID`` and is rejected. The unique VOID_RETURN ledger constraint is the DB backstop.
    """
    with transaction.atomic():
        locked = Invoice.objects.select_for_update().filter(pk=invoice.pk).first()
        if locked is None:
            raise NotFound("Invoice not found.")
        ensure_branch_writable(user, locked.branch_id)
        if locked.status == Invoice.Status.VOID:
            raise InvoiceStateError(
                "Invoice is already void.", details={"invoice_number": locked.invoice_number}
            )

        allocations = list(
            InvoiceItemAllocation.objects.filter(invoice_item__invoice=locked).select_related(
                "invoice_item"
            )
        )
        batches = {
            b.pk: b
            for b in InventoryBatch.objects.select_for_update()
            .filter(pk__in={a.batch_id for a in allocations})
            .order_by("medicine_id", "expiry_date", "id")  # same global order as create_invoice
        }

        movements = []
        for allocation in sorted(allocations, key=lambda a: lock_order_key(batches[a.batch_id])):
            batch = batches[allocation.batch_id]
            before = batch.quantity
            batch.quantity = before + allocation.quantity
            batch.save(update_fields=["quantity", "updated_at"])
            movements.append(
                record_movement(
                    batch=batch,
                    movement_type=StockMovement.MovementType.VOID_RETURN,
                    quantity_change=allocation.quantity,
                    quantity_before=before,
                    user=user,
                    reason=f"Void {locked.invoice_number}",
                    invoice_item=allocation.invoice_item,
                )
            )
        StockMovement.objects.bulk_create(movements)

        locked.status = Invoice.Status.VOID
        locked.voided_at = timezone.now()
        locked.voided_by = user
        locked.void_reason = (reason or "").strip()
        locked.save(update_fields=["status", "voided_at", "voided_by", "void_reason", "updated_at"])
    return locked
