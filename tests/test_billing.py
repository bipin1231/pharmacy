from decimal import Decimal
from unittest import mock

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.billing import services
from apps.billing.models import Invoice, InvoiceCounter, InvoiceItem, InvoiceItemAllocation
from apps.core.exceptions import BusinessValidationError, InsufficientStockError
from apps.inventory.models import InventoryBatch, StockMovement

from .factories import BatchFactory, BranchFactory, MedicineFactory, future_date, past_date
from .helpers import error_code

URL = "/api/v1/invoices/"

pytestmark = pytest.mark.django_db


def lines(*pairs):
    return [{"medicine": m.pk, "quantity": q} for m, q in pairs]


def body(branch, items, **extra):
    data = {"branch": branch.pk, "customer_name": "John Doe", "items": items}
    data.update(extra)
    return data


def sale(client, branch, *pairs, headers=None, **extra):
    return client.post(URL, body(branch, lines(*pairs), **extra), format="json", **(headers or {}))


def qty(batch):
    batch.refresh_from_db()
    return batch.quantity


# =================================================================== create: happy paths
def test_single_item_invoice_totals_stock_and_ledger(staff_a_client, staff_a, branch_a):
    med = MedicineFactory(price="12.50")
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)

    response = sale(staff_a_client, branch_a, (med, 3))

    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "COMPLETED"
    assert (data["subtotal"], data["discount_amount"], data["tax_amount"], data["total_amount"]) == (
        "37.50", "0.00", "0.00", "37.50",
    )  # fmt: skip
    item = data["items"][0]
    assert (item["quantity"], item["unit_price"], item["line_total"]) == (3, "12.50", "37.50")
    assert item["allocations"] == [
        {"batch": batch.pk, "batch_number": batch.batch_number, "expiry_date": str(batch.expiry_date), "quantity": 3}
    ]
    assert qty(batch) == 7

    movement = StockMovement.objects.get()
    assert movement.movement_type == "SALE"
    assert (movement.quantity_before, movement.quantity_change, movement.quantity_after) == (10, -3, 7)
    assert movement.created_by_id == staff_a.pk and movement.invoice_item_id == item["id"]


def test_multi_item_invoice_with_decimal_totals(admin_a_client, branch_a):
    a = MedicineFactory(price="10.10")
    b = MedicineFactory(price="2.55")
    BatchFactory(branch=branch_a, medicine=a, quantity=50)
    BatchFactory(branch=branch_a, medicine=b, quantity=50)

    response = sale(admin_a_client, branch_a, (a, 3), (b, 2), discount_amount="5.00", tax_amount="1.77")

    data = response.json()
    assert response.status_code == 201
    # 3 x 10.10 = 30.30 ; 2 x 2.55 = 5.10 ; subtotal 35.40 ; total = 35.40 - 5.00 + 1.77
    assert [i["line_total"] for i in data["items"]] == ["30.30", "5.10"]
    assert (data["subtotal"], data["discount_amount"], data["tax_amount"], data["total_amount"]) == (
        "35.40", "5.00", "1.77", "32.17",
    )  # fmt: skip


def test_money_uses_round_half_up_not_float_or_bankers_rounding():
    assert services.money("2.675") == Decimal("2.68")  # float math gives 2.67
    assert services.money("1.005") == Decimal("1.01")
    assert services.money("0.125") == Decimal("0.13")  # banker's rounding would give 0.12
    assert services.money("2.5") == Decimal("2.50")


def test_client_sent_totals_are_ignored(staff_a_client, branch_a):
    med = MedicineFactory(price="10.00")
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    response = sale(
        staff_a_client, branch_a, (med, 2),
        subtotal="0.01", total_amount="0.01", line_total="0.01", status="VOID", invoice_number="HACK-1",
    )  # fmt: skip
    data = response.json()
    assert response.status_code == 201
    assert (data["subtotal"], data["total_amount"], data["status"]) == ("20.00", "20.00", "COMPLETED")
    assert data["invoice_number"] != "HACK-1"


def test_unit_price_is_snapshotted_at_sale_time(staff_a_client, admin_a_client, branch_a):
    med = MedicineFactory(price="10.00")
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    invoice_id = sale(staff_a_client, branch_a, (med, 1)).json()["id"]
    med.price = Decimal("99.00")
    med.save()
    item = admin_a_client.get(f"{URL}{invoice_id}/").json()["items"][0]
    assert item["unit_price"] == "10.00"


def test_duplicate_lines_are_merged(staff_a_client, branch_a):
    med = MedicineFactory(price="4.00")
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=20)
    response = sale(staff_a_client, branch_a, (med, 2), (med, 3))
    data = response.json()
    assert response.status_code == 201
    assert len(data["items"]) == 1 and data["items"][0]["quantity"] == 5
    assert data["subtotal"] == "20.00"
    assert InvoiceItem.objects.count() == 1 and qty(batch) == 15


def test_invoice_number_format_and_per_branch_daily_sequence(staff_a_client, staff_b_client, branch_a, branch_b):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=50)
    BatchFactory(branch=branch_b, medicine=med, quantity=50)
    today = timezone.localdate().strftime("%Y%m%d")
    first = sale(staff_a_client, branch_a, (med, 1)).json()["invoice_number"]
    second = sale(staff_a_client, branch_a, (med, 1)).json()["invoice_number"]
    other = sale(staff_b_client, branch_b, (med, 1)).json()["invoice_number"]
    assert (first, second) == (f"BRA-{today}-0001", f"BRA-{today}-0002")
    assert other == f"BRB-{today}-0001"  # independent counter per branch


def test_failed_sale_does_not_burn_an_invoice_number(staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=1)
    assert sale(staff_a_client, branch_a, (med, 5)).status_code == 409
    ok = sale(staff_a_client, branch_a, (med, 1)).json()
    assert ok["invoice_number"].endswith("-0001")  # gap-free: rolled back with the sale


# =================================================================== FEFO / expiry
def test_fefo_draws_from_soonest_expiry_first_across_batches(staff_a_client, branch_a):
    med = MedicineFactory(price="1.00")
    late = BatchFactory(branch=branch_a, medicine=med, quantity=10, expiry_date=future_date(200))
    soon = BatchFactory(branch=branch_a, medicine=med, quantity=3, expiry_date=future_date(10))
    mid = BatchFactory(branch=branch_a, medicine=med, quantity=2, expiry_date=future_date(60))

    response = sale(staff_a_client, branch_a, (med, 6))

    allocations = response.json()["items"][0]["allocations"]
    assert [(a["batch"], a["quantity"]) for a in allocations] == [(soon.pk, 3), (mid.pk, 2), (late.pk, 1)]
    assert (qty(soon), qty(mid), qty(late)) == (0, 0, 9)
    assert StockMovement.objects.filter(movement_type="SALE").count() == 3
    assert InvoiceItemAllocation.objects.count() == 3


def test_expired_batches_are_skipped(staff_a_client, branch_a):
    med = MedicineFactory()
    expired = BatchFactory(branch=branch_a, medicine=med, quantity=50, expiry_date=past_date(1))
    fresh = BatchFactory(branch=branch_a, medicine=med, quantity=5, expiry_date=future_date(30))

    too_many = sale(staff_a_client, branch_a, (med, 6))
    assert too_many.status_code == 409  # the 50 expired units don't count
    assert too_many.json()["error"]["details"]["items"] == [
        {"medicine": med.pk, "requested": 6, "available": 5}
    ]

    assert sale(staff_a_client, branch_a, (med, 5)).status_code == 201
    assert (qty(expired), qty(fresh)) == (50, 0)


def test_batch_expiring_today_is_still_sellable_and_empty_batches_are_ignored(staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=0, expiry_date=future_date(5))
    today_batch = BatchFactory(branch=branch_a, medicine=med, quantity=2, expiry_date=future_date(0))
    assert sale(staff_a_client, branch_a, (med, 2)).status_code == 201
    assert qty(today_batch) == 0


def test_stock_is_only_taken_from_the_invoice_branch(staff_a_client, branch_a, branch_b):
    med = MedicineFactory()
    other = BatchFactory(branch=branch_b, medicine=med, quantity=100)
    assert sale(staff_a_client, branch_a, (med, 1)).status_code == 409  # branch A has none
    assert qty(other) == 100


# =================================================================== insufficient stock / atomicity
def test_insufficient_stock_is_409_with_details_and_changes_nothing(staff_a_client, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=2)
    response = sale(staff_a_client, branch_a, (med, 3))
    assert response.status_code == 409
    assert error_code(response) == "insufficient_stock"
    assert response.json()["error"]["details"]["items"][0] == {"medicine": med.pk, "requested": 3, "available": 2}
    assert qty(batch) == 2
    assert not Invoice.objects.exists() and not StockMovement.objects.exists()


def test_insufficient_second_item_rolls_back_the_first(staff_a_client, branch_a):
    ok_med, short_med = MedicineFactory(), MedicineFactory()
    ok_batch = BatchFactory(branch=branch_a, medicine=ok_med, quantity=10)
    short_batch = BatchFactory(branch=branch_a, medicine=short_med, quantity=1)

    response = sale(staff_a_client, branch_a, (ok_med, 4), (short_med, 2))

    assert response.status_code == 409
    assert (qty(ok_batch), qty(short_batch)) == (10, 1)  # first item's deduction rolled back
    assert not Invoice.objects.exists()
    assert not InvoiceItem.objects.exists()
    assert not InvoiceItemAllocation.objects.exists()
    assert not StockMovement.objects.exists()
    assert not InvoiceCounter.objects.filter(last_value__gt=0).exists()


def test_every_short_item_is_reported(staff_a_client, branch_a):
    a, b = MedicineFactory(), MedicineFactory()
    response = sale(staff_a_client, branch_a, (a, 1), (b, 2))
    assert {i["medicine"] for i in response.json()["error"]["details"]["items"]} == {a.pk, b.pk}


def test_exception_after_stock_deduction_leaves_no_partial_data(staff_a, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    data = {"branch": branch_a, "customer_name": "X", "items": [{"medicine": med, "quantity": 4}]}

    # blow up at the very last write: invoice, items, allocations and the quantity UPDATE already ran
    with mock.patch.object(StockMovement.objects, "bulk_create", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            services.create_invoice(staff_a, data)

    assert qty(batch) == 10
    assert not Invoice.objects.exists() and not InvoiceItem.objects.exists()
    assert not InvoiceItemAllocation.objects.exists() and not StockMovement.objects.exists()
    assert not InvoiceCounter.objects.filter(last_value__gt=0).exists()


# =================================================================== validation
@pytest.mark.parametrize(
    "mutate,code",
    [
        (lambda d, m: d.update(items=[]), "validation_error"),
        (lambda d, m: d.pop("items"), "validation_error"),
        (lambda d, m: d.update(items=[{"medicine": m.pk, "quantity": 0}]), "validation_error"),
        (lambda d, m: d.update(items=[{"medicine": m.pk, "quantity": -2}]), "validation_error"),
        (lambda d, m: d.update(items=[{"medicine": m.pk, "quantity": 1.5}]), "validation_error"),
        (lambda d, m: d.update(items=[{"medicine": 999999, "quantity": 1}]), "validation_error"),
        (lambda d, m: d.update(items=[{"quantity": 1}]), "validation_error"),  # medicine missing
        (lambda d, m: d.update(discount_amount="-1.00"), "validation_error"),
        (lambda d, m: d.update(tax_amount="-0.01"), "validation_error"),
        (lambda d, m: d.update(discount_amount="1.001"), "validation_error"),
        (lambda d, m: d.update(discount_amount="abc"), "validation_error"),
        (lambda d, m: d.pop("customer_name"), "validation_error"),
        (lambda d, m: d.update(customer_name=""), "validation_error"),
        (lambda d, m: d.pop("branch"), "validation_error"),
    ],
)
def test_invalid_payloads_are_400(staff_a_client, branch_a, mutate, code):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=10)
    data = body(branch_a, lines((med, 1)))
    mutate(data, med)
    response = staff_a_client.post(URL, data, format="json")
    assert response.status_code == 400
    assert error_code(response) == code
    assert not Invoice.objects.exists()


def test_too_many_lines_is_400(staff_a_client, branch_a):
    meds = MedicineFactory.create_batch(101)
    response = staff_a_client.post(URL, body(branch_a, lines(*[(m, 1) for m in meds])), format="json")
    assert response.status_code == 400


def test_discount_greater_than_subtotal_is_rejected(staff_a_client, branch_a):
    med = MedicineFactory(price="10.00")
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=5)
    response = sale(staff_a_client, branch_a, (med, 1), discount_amount="10.01")
    assert response.status_code == 400
    assert error_code(response) == "discount_exceeds_subtotal"
    assert qty(batch) == 5 and not Invoice.objects.exists()


def test_discount_equal_to_subtotal_gives_zero_total_plus_tax(staff_a_client, branch_a):
    med = MedicineFactory(price="10.00")
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    data = sale(staff_a_client, branch_a, (med, 1), discount_amount="10.00", tax_amount="0.50").json()
    assert data["total_amount"] == "0.50"


def test_inactive_medicine_cannot_be_sold(staff_a_client, branch_a):
    med = MedicineFactory(is_active=False)
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    assert sale(staff_a_client, branch_a, (med, 1)).status_code == 400


def test_service_rechecks_inactive_medicine_even_if_serializer_was_bypassed(staff_a, branch_a):
    med = MedicineFactory(is_active=False)
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    data = {"branch": branch_a, "customer_name": "X", "items": [{"medicine": med, "quantity": 1}]}
    with pytest.raises(BusinessValidationError) as exc:
        services.create_invoice(staff_a, data)
    assert exc.value.detail.code == "invalid_medicine"


# =================================================================== branch isolation & RBAC
def test_cannot_create_invoice_for_another_branch(staff_a_client, admin_a_client, branch_b):
    med = MedicineFactory()
    BatchFactory(branch=branch_b, medicine=med, quantity=5)
    for client in (staff_a_client, admin_a_client):
        assert sale(client, branch_b, (med, 1)).status_code == 400
    assert not Invoice.objects.exists()


def test_service_refuses_a_branch_the_user_cannot_write(staff_a, branch_b):
    from rest_framework.exceptions import PermissionDenied

    med = MedicineFactory()
    BatchFactory(branch=branch_b, medicine=med, quantity=5)
    data = {"branch": branch_b, "customer_name": "X", "items": [{"medicine": med, "quantity": 1}]}
    with pytest.raises(PermissionDenied):
        services.create_invoice(staff_a, data)


def test_super_admin_can_sell_in_any_active_branch_but_not_an_inactive_one(super_client, branch_b):
    med = MedicineFactory()
    BatchFactory(branch=branch_b, medicine=med, quantity=5)
    assert sale(super_client, branch_b, (med, 1)).status_code == 201
    branch_b.is_active = False
    branch_b.save()
    assert sale(super_client, branch_b, (med, 1)).status_code == 400


def test_unauthenticated_is_401(api_client):
    assert api_client.get(URL).status_code == 401
    assert api_client.post(URL, {}, format="json").status_code == 401


def _make_invoices(branch_a, branch_b, staff_a, admin_a, staff_b):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=100)
    BatchFactory(branch=branch_b, medicine=med, quantity=100)
    from .conftest import client_for

    ids = {}
    for key, user, branch in [("staff_a", staff_a, branch_a), ("admin_a", admin_a, branch_a), ("staff_b", staff_b, branch_b)]:
        ids[key] = sale(client_for(user), branch, (med, 1)).json()["id"]
    return ids


def _listed(response):
    return {row["id"] for row in response.json()["results"]}


def test_view_scoping_staff_own_only_admin_branch_super_all(
    staff_a, admin_a, staff_b, branch_a, branch_b, staff_a_client, admin_a_client, super_client, staff_b_client
):
    ids = _make_invoices(branch_a, branch_b, staff_a, admin_a, staff_b)
    assert _listed(staff_a_client.get(URL)) == {ids["staff_a"]}  # only ones they created
    assert _listed(admin_a_client.get(URL)) == {ids["staff_a"], ids["admin_a"]}  # whole branch
    assert _listed(staff_b_client.get(URL)) == {ids["staff_b"]}
    assert _listed(super_client.get(URL)) == set(ids.values())


def test_retrieve_out_of_scope_is_404_not_403(
    staff_a, admin_a, staff_b, branch_a, branch_b, staff_a_client, admin_a_client
):
    ids = _make_invoices(branch_a, branch_b, staff_a, admin_a, staff_b)
    assert staff_a_client.get(f"{URL}{ids['admin_a']}/").status_code == 404  # same branch, not theirs
    assert staff_a_client.get(f"{URL}{ids['staff_b']}/").status_code == 404  # other branch
    other = admin_a_client.get(f"{URL}{ids['staff_b']}/")
    assert other.status_code == 404 and error_code(other) == "not_found"
    assert admin_a_client.get(f"{URL}{ids['staff_a']}/").status_code == 200


def test_invoices_cannot_be_modified_or_deleted_via_api(super_client, staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    pk = sale(staff_a_client, branch_a, (med, 1)).json()["id"]
    assert super_client.patch(f"{URL}{pk}/", {"customer_name": "x"}, format="json").status_code == 405
    assert super_client.put(f"{URL}{pk}/", {}, format="json").status_code == 405
    assert super_client.delete(f"{URL}{pk}/").status_code == 405


def test_list_filters_search_and_pagination(admin_a_client, staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=100)
    first = sale(staff_a_client, branch_a, (med, 1), customer_name="Alice Smith").json()
    sale(staff_a_client, branch_a, (med, 1), customer_name="Bob Jones")
    assert _listed(admin_a_client.get(URL, {"search": "alice"})) == {first["id"]}
    assert _listed(admin_a_client.get(URL, {"search": first["invoice_number"]})) == {first["id"]}
    assert admin_a_client.get(URL, {"status": "VOID"}).json()["count"] == 0
    assert admin_a_client.get(URL, {"page_size": 1}).json()["next"]


def test_invoice_list_has_no_n_plus_one(admin_a_client, staff_a_client, branch_a, django_assert_max_num_queries):
    meds = MedicineFactory.create_batch(3)
    for m in meds:
        BatchFactory(branch=branch_a, medicine=m, quantity=100)
        BatchFactory(branch=branch_a, medicine=m, quantity=100)
    for _ in range(4):
        sale(staff_a_client, branch_a, *[(m, 2) for m in meds])
    with django_assert_max_num_queries(8):
        response = admin_a_client.get(URL)
    assert response.status_code == 200 and response.json()["count"] == 4


# =================================================================== idempotency
def test_idempotency_key_replay_returns_original_and_does_not_double_deduct(staff_a_client, branch_a):
    med = MedicineFactory(price="5.00")
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    headers = {"HTTP_IDEMPOTENCY_KEY": "order-123"}

    first = sale(staff_a_client, branch_a, (med, 3), headers=headers)
    replay = sale(staff_a_client, branch_a, (med, 3), headers=headers)

    assert first.status_code == 201 and replay.status_code == 200
    assert replay.json() == first.json()
    assert replay["Idempotent-Replayed"] == "true"
    assert qty(batch) == 7  # deducted once
    assert Invoice.objects.count() == 1 and StockMovement.objects.count() == 1


def test_replay_survives_stock_running_out_in_between(staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=1)
    headers = {"HTTP_IDEMPOTENCY_KEY": "last-unit"}
    assert sale(staff_a_client, branch_a, (med, 1), headers=headers).status_code == 201
    replay = sale(staff_a_client, branch_a, (med, 1), headers=headers)
    assert replay.status_code == 200  # not a 409, even though stock is now 0


def test_same_key_with_different_body_is_409(staff_a_client, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    headers = {"HTTP_IDEMPOTENCY_KEY": "k1"}
    assert sale(staff_a_client, branch_a, (med, 1), headers=headers).status_code == 201
    conflict = sale(staff_a_client, branch_a, (med, 2), headers=headers)
    assert conflict.status_code == 409 and error_code(conflict) == "idempotency_conflict"
    assert qty(batch) == 9 and Invoice.objects.count() == 1


def test_idempotency_keys_are_scoped_per_user(staff_a_client, admin_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=10)
    headers = {"HTTP_IDEMPOTENCY_KEY": "shared"}
    assert sale(staff_a_client, branch_a, (med, 1), headers=headers).status_code == 201
    assert sale(admin_a_client, branch_a, (med, 1), headers=headers).status_code == 201
    assert Invoice.objects.count() == 2


def test_requests_without_a_key_are_never_deduplicated(staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=10)
    assert sale(staff_a_client, branch_a, (med, 1)).status_code == 201
    assert sale(staff_a_client, branch_a, (med, 1)).status_code == 201
    assert Invoice.objects.count() == 2 and Invoice.objects.filter(idempotency_key__isnull=True).count() == 2


def test_overlong_idempotency_key_is_400(staff_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=10)
    assert sale(staff_a_client, branch_a, (med, 1), headers={"HTTP_IDEMPOTENCY_KEY": "k" * 256}).status_code == 400


def test_unique_idempotency_constraint_is_enforced_by_the_database(staff_a, branch_a):
    kwargs = dict(branch=branch_a, created_by=staff_a, customer_name="x", subtotal=1, total_amount=1, idempotency_key="dup")
    Invoice.objects.create(invoice_number="N-1", **kwargs)
    with pytest.raises(IntegrityError), transaction.atomic():
        Invoice.objects.create(invoice_number="N-2", **kwargs)


# =================================================================== void
def _sold(staff_a_client, branch_a):
    med = MedicineFactory(price="2.00")
    soon = BatchFactory(branch=branch_a, medicine=med, quantity=3, expiry_date=future_date(10))
    late = BatchFactory(branch=branch_a, medicine=med, quantity=10, expiry_date=future_date(100))
    invoice = sale(staff_a_client, branch_a, (med, 5)).json()  # 3 from soon, 2 from late
    return med, soon, late, invoice


def test_void_restores_exact_batch_quantities_and_writes_ledger(admin_a_client, admin_a, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    assert (qty(soon), qty(late)) == (0, 8)

    response = admin_a_client.post(f"{URL}{invoice['id']}/void/", {"reason": "Returned"}, format="json")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "VOID" and data["void_reason"] == "Returned"
    assert data["voided_by"] == admin_a.pk and data["voided_at"]
    assert (qty(soon), qty(late)) == (3, 10)  # exactly what was taken, from exactly those batches

    returns = StockMovement.objects.filter(movement_type="VOID_RETURN").order_by("batch__expiry_date")
    assert [(m.batch_id, m.quantity_before, m.quantity_change, m.quantity_after) for m in returns] == [
        (soon.pk, 0, 3, 3), (late.pk, 8, 2, 10),
    ]  # fmt: skip
    assert all(m.invoice_item_id == invoice["items"][0]["id"] for m in returns)


def test_void_is_exact_even_when_other_sales_happened_in_between(admin_a_client, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)  # soon 0, late 8
    sale(staff_a_client, branch_a, (med, 4))  # late 4
    admin_a_client.post(f"{URL}{invoice['id']}/void/", {}, format="json")
    assert (qty(soon), qty(late)) == (3, 6)  # +3 to soon, +2 to late


def test_double_void_is_rejected_and_restores_nothing_twice(admin_a_client, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    url = f"{URL}{invoice['id']}/void/"
    assert admin_a_client.post(url, {}, format="json").status_code == 200
    second = admin_a_client.post(url, {}, format="json")
    assert second.status_code == 409 and error_code(second) == "invoice_already_void"
    assert (qty(soon), qty(late)) == (3, 10)
    assert StockMovement.objects.filter(movement_type="VOID_RETURN").count() == 2


def test_void_works_even_if_the_batch_has_since_expired(admin_a_client, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    InventoryBatch.objects.filter(pk=soon.pk).update(expiry_date=past_date(1))
    assert admin_a_client.post(f"{URL}{invoice['id']}/void/", {}, format="json").status_code == 200
    assert qty(soon) == 3


def test_void_permissions(staff_a_client, admin_a_client, admin_b_client, super_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    url = f"{URL}{invoice['id']}/void/"
    forbidden = staff_a_client.post(url, {}, format="json")  # staff may not void, even their own
    assert forbidden.status_code == 403 and error_code(forbidden) == "permission_denied"
    assert admin_b_client.post(url, {}, format="json").status_code == 404  # other branch: invisible
    assert Invoice.objects.get(pk=invoice["id"]).status == "COMPLETED"
    assert super_client.post(url, {}, format="json").status_code == 200


def test_void_of_unknown_invoice_is_404(admin_a_client):
    assert admin_a_client.post(f"{URL}999999/void/", {}, format="json").status_code == 404


def test_voided_invoice_stays_in_history_and_is_filterable(admin_a_client, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    admin_a_client.post(f"{URL}{invoice['id']}/void/", {}, format="json")
    assert _listed(admin_a_client.get(URL, {"status": "VOID"})) == {invoice["id"]}
    assert admin_a_client.get(f"{URL}{invoice['id']}/").json()["status"] == "VOID"


def test_void_leaves_nothing_half_done_if_it_fails_midway(admin_a, staff_a_client, branch_a):
    med, soon, late, invoice = _sold(staff_a_client, branch_a)
    with mock.patch.object(StockMovement.objects, "bulk_create", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            services.void_invoice(admin_a, Invoice.objects.get(pk=invoice["id"]), "x")
    assert (qty(soon), qty(late)) == (0, 8)  # restores rolled back
    assert Invoice.objects.get(pk=invoice["id"]).status == "COMPLETED"


# =================================================================== DB-level guards
def test_database_blocks_a_duplicate_sale_deduction_for_the_same_item_and_batch(staff_a, staff_a_client, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    item_id = sale(staff_a_client, branch_a, (med, 2)).json()["items"][0]["id"]
    with pytest.raises(IntegrityError), transaction.atomic():
        StockMovement.objects.create(
            batch=batch, branch=branch_a, medicine=med, movement_type="SALE", quantity_change=-1,
            quantity_before=8, quantity_after=7, invoice_item_id=item_id, created_by=staff_a,
        )  # fmt: skip


def test_database_blocks_inconsistent_invoice_totals(staff_a, branch_a):
    with pytest.raises(IntegrityError), transaction.atomic():
        Invoice.objects.create(
            invoice_number="BAD-1", branch=branch_a, created_by=staff_a, customer_name="x",
            subtotal=100, discount_amount=5, tax_amount=0, total_amount=99,
        )  # fmt: skip


def test_database_blocks_negative_amounts_and_bad_line_totals(staff_a, branch_a):
    with pytest.raises(IntegrityError), transaction.atomic():
        Invoice.objects.create(
            invoice_number="BAD-2", branch=branch_a, created_by=staff_a, customer_name="x",
            subtotal=10, discount_amount=15, tax_amount=0, total_amount=-5,
        )  # fmt: skip
    invoice = Invoice.objects.create(
        invoice_number="OK-1", branch=branch_a, created_by=staff_a, customer_name="x",
        subtotal=10, total_amount=10,
    )  # fmt: skip
    med = MedicineFactory()
    with pytest.raises(IntegrityError), transaction.atomic():
        InvoiceItem.objects.create(invoice=invoice, medicine=med, quantity=3, unit_price="3.33", line_total="10.00")


def test_invoice_with_ledger_entries_cannot_be_deleted(staff_a_client, branch_a):
    from django.db.models import ProtectedError

    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=5)
    pk = sale(staff_a_client, branch_a, (med, 1)).json()["id"]
    with pytest.raises(ProtectedError):
        Invoice.objects.get(pk=pk).delete()


def test_invoice_numbers_come_from_the_locked_counter_row_not_a_count(branch_a):
    other = BranchFactory()
    today = timezone.localdate()
    assert services.next_invoice_number(branch_a, today).endswith("-0001")
    assert services.next_invoice_number(branch_a, today).endswith("-0002")
    assert services.next_invoice_number(other, today).startswith(other.code)
    assert InvoiceCounter.objects.get(branch=branch_a, date=today).last_value == 2


def test_allocate_fefo_pure_function_reports_shortage_and_picks_in_order():
    med_id = 1

    class B:  # minimal stand-in: allocation only needs these attributes
        def __init__(self, pk, quantity):
            self.pk, self.medicine_id, self.quantity = pk, med_id, quantity

    plan = services.allocate_fefo({med_id: 5}, [B(1, 2), B(2, 2), B(3, 9)])
    assert [(b.pk, q) for b, q in plan[med_id]] == [(1, 2), (2, 2), (3, 1)]
    with pytest.raises(InsufficientStockError) as exc:
        services.allocate_fefo({med_id: 99}, [B(1, 2)])
    assert exc.value.extra["items"] == [{"medicine": med_id, "requested": 99, "available": 2}]
