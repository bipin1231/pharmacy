"""Real-concurrency tests: N threads, each on its own PostgreSQL connection, racing on the
same rows. They need ``transaction=True`` so commits are real and row locks actually contend
(inside the default per-test transaction every thread would share one uncommitted snapshot).
"""

import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections
from django.db.models import Sum

from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceItemAllocation
from apps.core.exceptions import InsufficientStockError, InvoiceStateError
from apps.inventory import services as inventory
from apps.inventory.models import InventoryBatch, StockMovement

from .factories import BatchFactory, MedicineFactory, future_date

pytestmark = pytest.mark.django_db(transaction=True)

THREADS = 15


def run_concurrently(fn, count):
    """Run ``fn(i)`` in ``count`` threads released at the same instant.

    Returns a list of ``("ok", result)`` / ``("err", exception)`` in submission order.
    """
    barrier = threading.Barrier(count)

    def worker(i):
        try:
            barrier.wait(timeout=30)
            return ("ok", fn(i))
        except Exception as exc:  # noqa: BLE001 - we assert on the exception types below
            return ("err", exc)
        finally:
            connections.close_all()  # each thread owns a connection; release it

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(worker, range(count)))


def payload(branch, *pairs, **extra):
    data = {"branch": branch, "customer_name": "Walk-in", "items": [{"medicine": m, "quantity": q} for m, q in pairs]}
    data.update(extra)
    return data


def outcomes(results):
    return Counter(kind if kind == "ok" else type(value).__name__ for kind, value in results)


def assert_no_unexpected_errors(results, allowed=()):
    unexpected = [v for k, v in results if k == "err" and not isinstance(v, allowed)]
    assert not unexpected, f"unexpected errors: {unexpected!r}"


def test_n_threads_buying_the_last_units_sell_exactly_what_exists(staff_a, branch_a):
    med = MedicineFactory(price="10.00")
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=5)

    results = run_concurrently(lambda i: billing.create_invoice(staff_a, payload(branch_a, (med, 1))), THREADS)

    assert_no_unexpected_errors(results, allowed=(InsufficientStockError,))
    assert outcomes(results) == {"ok": 5, "InsufficientStockError": THREADS - 5}  # the rest get 409

    batch.refresh_from_db()
    assert batch.quantity == 0  # never negative, never oversold
    assert Invoice.objects.count() == 5
    sold = -StockMovement.objects.filter(movement_type="SALE").aggregate(s=Sum("quantity_change"))["s"]
    assert sold == 5  # ledger matches stock exactly
    assert InvoiceItemAllocation.objects.aggregate(s=Sum("quantity"))["s"] == 5
    # a consistent ledger chain: every SALE row's before/after lines up with the batch history
    after_values = sorted(StockMovement.objects.values_list("quantity_after", flat=True))
    assert after_values == [0, 1, 2, 3, 4]
    # invoice numbers are unique and gap-free even though 10 attempts failed
    numbers = sorted(Invoice.objects.values_list("invoice_number", flat=True))
    assert [n.rsplit("-", 1)[1] for n in numbers] == ["0001", "0002", "0003", "0004", "0005"]


def test_concurrent_multi_unit_sales_never_oversell_across_fefo_batches(staff_a, branch_a):
    med = MedicineFactory()
    soon = BatchFactory(branch=branch_a, medicine=med, quantity=7, expiry_date=future_date(10))
    late = BatchFactory(branch=branch_a, medicine=med, quantity=6, expiry_date=future_date(90))

    # 13 units exist; 10 threads each want 2 -> exactly 6 can succeed (12 units), 4 must fail
    results = run_concurrently(lambda i: billing.create_invoice(staff_a, payload(branch_a, (med, 2))), 10)

    assert_no_unexpected_errors(results, allowed=(InsufficientStockError,))
    assert outcomes(results) == {"ok": 6, "InsufficientStockError": 4}
    soon.refresh_from_db()
    late.refresh_from_db()
    assert soon.quantity == 0 and late.quantity == 1  # FEFO: older batch drained first
    assert soon.quantity >= 0 and late.quantity >= 0
    assert -StockMovement.objects.aggregate(s=Sum("quantity_change"))["s"] == 12


def test_opposite_line_orders_do_not_deadlock(staff_a, branch_a):
    a, b = MedicineFactory(), MedicineFactory()
    BatchFactory(branch=branch_a, medicine=a, quantity=100)
    BatchFactory(branch=branch_a, medicine=b, quantity=100)

    def sell(i):
        pairs = [(a, 1), (b, 1)] if i % 2 == 0 else [(b, 1), (a, 1)]  # opposite request order
        return billing.create_invoice(staff_a, payload(branch_a, *pairs))

    results = run_concurrently(sell, 20)

    assert outcomes(results) == {"ok": 20}  # a deadlock would surface as an OperationalError
    assert InventoryBatch.objects.filter(medicine=a).first().quantity == 80
    assert InventoryBatch.objects.filter(medicine=b).first().quantity == 80


def test_concurrent_requests_with_the_same_idempotency_key_create_one_invoice(staff_a, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=1)  # scarce: a naive retry would 409

    results = run_concurrently(
        lambda i: billing.create_invoice(staff_a, payload(branch_a, (med, 1)), idempotency_key="same-key"), 8
    )

    assert_no_unexpected_errors(results)  # no InsufficientStockError either: losers replay
    created = [created for kind, (invoice, created) in results if kind == "ok"]
    assert created.count(True) == 1 and created.count(False) == 7
    assert len({invoice.pk for kind, (invoice, _) in results if kind == "ok"}) == 1
    batch.refresh_from_db()
    assert batch.quantity == 0
    assert Invoice.objects.count() == 1 and StockMovement.objects.filter(movement_type="SALE").count() == 1


def test_concurrent_voids_restore_stock_exactly_once(admin_a, staff_a, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    invoice, _ = billing.create_invoice(staff_a, payload(branch_a, (med, 4)))
    batch.refresh_from_db()
    assert batch.quantity == 6

    results = run_concurrently(lambda i: billing.void_invoice(admin_a, invoice, "race"), 8)

    assert_no_unexpected_errors(results, allowed=(InvoiceStateError,))
    assert outcomes(results) == {"ok": 1, "InvoiceStateError": 7}
    batch.refresh_from_db()
    assert batch.quantity == 10  # restored once, not 8 times
    assert StockMovement.objects.filter(movement_type="VOID_RETURN").count() == 1


def test_sales_and_voids_running_together_keep_stock_consistent_and_do_not_deadlock(admin_a, staff_a, branch_a):
    med = MedicineFactory()
    soon = BatchFactory(branch=branch_a, medicine=med, quantity=5, expiry_date=future_date(10))
    late = BatchFactory(branch=branch_a, medicine=med, quantity=5, expiry_date=future_date(90))
    seeded = [billing.create_invoice(staff_a, payload(branch_a, (med, 2)))[0] for _ in range(4)]  # 8 sold, 2 left

    def work(i):
        if i < 4:
            return billing.void_invoice(admin_a, seeded[i], "bulk void")
        return billing.create_invoice(staff_a, payload(branch_a, (med, 1)))

    results = run_concurrently(work, 12)  # 4 voids racing 8 new sales

    assert_no_unexpected_errors(results, allowed=(InsufficientStockError,))
    soon.refresh_from_db()
    late.refresh_from_db()
    assert soon.quantity >= 0 and late.quantity >= 0
    # conservation: initial 10 + purchases(0) + sum(all ledger changes) == what is physically on the shelf
    ledger_total = StockMovement.objects.aggregate(s=Sum("quantity_change"))["s"]
    assert 10 + ledger_total == soon.quantity + late.quantity
    assert not StockMovement.objects.filter(quantity_after__lt=0).exists()


def test_concurrent_adjustments_never_drive_a_batch_negative(admin_a, branch_a):
    batch = BatchFactory(branch=branch_a, quantity=6)

    results = run_concurrently(
        lambda i: inventory.adjust_stock(user=admin_a, batch=batch, quantity_change=-1, reason="shrinkage"), 10
    )

    assert_no_unexpected_errors(results, allowed=(InsufficientStockError,))
    assert outcomes(results) == {"ok": 6, "InsufficientStockError": 4}
    batch.refresh_from_db()
    assert batch.quantity == 0
    assert StockMovement.objects.filter(movement_type="ADJUSTMENT").count() == 6


def test_concurrent_sale_and_adjustment_serialise_on_the_batch_row(admin_a, staff_a, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)

    def work(i):
        if i % 2 == 0:
            return billing.create_invoice(staff_a, payload(branch_a, (med, 1)))
        return inventory.adjust_stock(user=admin_a, batch=batch, quantity_change=-1, reason="damaged")

    results = run_concurrently(work, 10)  # 5 sales + 5 write-offs == exactly the 10 units on hand

    assert outcomes(results) == {"ok": 10}
    batch.refresh_from_db()
    assert batch.quantity == 0
    assert -StockMovement.objects.aggregate(s=Sum("quantity_change"))["s"] == 10
