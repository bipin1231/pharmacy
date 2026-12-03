import pytest
from django.db import IntegrityError, connection, transaction

from apps.inventory import services
from apps.inventory.models import InventoryBatch, LedgerImmutableError, StockMovement

from .factories import BatchFactory, MedicineFactory, future_date, past_date
from .helpers import error_code

BATCH_URL = "/api/v1/inventory/batches/"
MOVE_URL = "/api/v1/inventory/movements/"

pytestmark = pytest.mark.django_db


def _payload(branch, medicine, **overrides):
    data = {
        "branch": branch.pk,
        "medicine": medicine.pk,
        "batch_number": "LOT-1",
        "expiry_date": str(future_date(300)),
        "quantity": 50,
        "cost_price": "2.50",
    }
    data.update(overrides)
    return data


def _ids(response):
    return {row["id"] for row in response.json()["results"]}


# ------------------------------------------------------------------ receive stock
def test_admin_receives_batch_and_ledger_entry_is_written(admin_a_client, admin_a, branch_a):
    med = MedicineFactory()
    response = admin_a_client.post(BATCH_URL, _payload(branch_a, med), format="json")
    assert response.status_code == 201
    body = response.json()
    assert body["quantity"] == 50 and body["branch"] == branch_a.pk

    move = StockMovement.objects.get()
    assert move.movement_type == StockMovement.MovementType.PURCHASE
    assert (move.quantity_before, move.quantity_change, move.quantity_after) == (0, 50, 50)
    assert move.created_by_id == admin_a.pk and move.batch_id == body["id"]


def test_super_admin_can_receive_into_any_branch(super_client, branch_b):
    med = MedicineFactory()
    assert super_client.post(BATCH_URL, _payload(branch_b, med), format="json").status_code == 201


def test_staff_cannot_write_stock(staff_a_client, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med)
    assert staff_a_client.post(BATCH_URL, _payload(branch_a, med), format="json").status_code == 403
    assert staff_a_client.patch(f"{BATCH_URL}{batch.pk}/", {"cost_price": "1"}, format="json").status_code == 403
    adjust = staff_a_client.post(f"{BATCH_URL}{batch.pk}/adjust/", {"quantity_change": 1, "reason": "x"}, format="json")
    assert adjust.status_code == 403
    assert error_code(adjust) == "permission_denied"
    batch.refresh_from_db()
    assert batch.quantity == 100 and not StockMovement.objects.exists()


def test_branch_admin_cannot_receive_into_other_branch(admin_a_client, branch_b):
    med = MedicineFactory()
    response = admin_a_client.post(BATCH_URL, _payload(branch_b, med), format="json")
    assert response.status_code == 400  # branch id is not a valid choice for this user
    assert not InventoryBatch.objects.exists()


def test_cannot_receive_into_inactive_branch(super_client, branch_a):
    branch_a.is_active = False
    branch_a.save()
    response = super_client.post(BATCH_URL, _payload(branch_a, MedicineFactory()), format="json")
    assert response.status_code == 400


def test_duplicate_batch_is_409(admin_a_client, branch_a):
    med = MedicineFactory()
    assert admin_a_client.post(BATCH_URL, _payload(branch_a, med), format="json").status_code == 201
    dup = admin_a_client.post(BATCH_URL, _payload(branch_a, med), format="json")
    assert dup.status_code == 409
    assert error_code(dup) == "duplicate_batch"
    assert InventoryBatch.objects.count() == 1
    assert StockMovement.objects.count() == 1  # the failed attempt left no ledger row


def test_same_batch_number_allowed_for_other_medicine_or_branch(super_client, branch_a, branch_b):
    m1, m2 = MedicineFactory(), MedicineFactory()
    for branch, med in [(branch_a, m1), (branch_a, m2), (branch_b, m1)]:
        assert super_client.post(BATCH_URL, _payload(branch, med), format="json").status_code == 201


@pytest.mark.parametrize(
    "override",
    [
        {"quantity": 0},
        {"quantity": -5},
        {"quantity": 1.5},
        {"cost_price": "-1.00"},
        {"batch_number": ""},
        {"batch_number": "   "},
        {"expiry_date": str(past_date(1))},
        {"expiry_date": "not-a-date"},
    ],
)
def test_invalid_batch_input_is_400(admin_a_client, branch_a, override):
    response = admin_a_client.post(BATCH_URL, _payload(branch_a, MedicineFactory(), **override), format="json")
    assert response.status_code == 400
    assert error_code(response) == "validation_error"


def test_missing_batch_number_is_400(admin_a_client, branch_a):
    data = _payload(branch_a, MedicineFactory())
    del data["batch_number"]
    assert admin_a_client.post(BATCH_URL, data, format="json").status_code == 400


def test_cannot_receive_inactive_medicine(admin_a_client, branch_a):
    med = MedicineFactory(is_active=False)
    assert admin_a_client.post(BATCH_URL, _payload(branch_a, med), format="json").status_code == 400


# ------------------------------------------------------------------ patch rules
def test_patch_may_change_expiry_and_cost_only(admin_a_client, branch_a):
    batch = BatchFactory(branch=branch_a)
    new_expiry = str(future_date(500))
    response = admin_a_client.patch(
        f"{BATCH_URL}{batch.pk}/", {"expiry_date": new_expiry, "cost_price": "9.99"}, format="json"
    )
    assert response.status_code == 200
    batch.refresh_from_db()
    assert str(batch.expiry_date) == new_expiry and str(batch.cost_price) == "9.99"


@pytest.mark.parametrize("field,value", [("quantity", 5), ("batch_number", "NEW"), ("branch", 1), ("medicine", 1)])
def test_patch_rejects_quantity_and_identity_fields(admin_a_client, branch_a, field, value):
    batch = BatchFactory(branch=branch_a)
    response = admin_a_client.patch(f"{BATCH_URL}{batch.pk}/", {field: value}, format="json")
    assert response.status_code == 400
    batch.refresh_from_db()
    assert batch.quantity == 100 and not StockMovement.objects.exists()


def test_put_and_delete_not_allowed(admin_a_client, branch_a):
    batch = BatchFactory(branch=branch_a)
    assert admin_a_client.put(f"{BATCH_URL}{batch.pk}/", {}, format="json").status_code == 405
    assert admin_a_client.delete(f"{BATCH_URL}{batch.pk}/").status_code == 405


# ------------------------------------------------------------------ adjust
def test_adjust_up_and_down_write_correct_ledger_rows(admin_a_client, admin_a, branch_a):
    batch = BatchFactory(branch=branch_a, quantity=20)
    url = f"{BATCH_URL}{batch.pk}/adjust/"

    up = admin_a_client.post(url, {"quantity_change": 5, "reason": "Found extra stock"}, format="json")
    assert up.status_code == 200
    assert up.json()["batch"]["quantity"] == 25
    assert up.json()["movement"]["movement_type"] == "ADJUSTMENT"

    down = admin_a_client.post(url, {"quantity_change": -10, "reason": "Damaged"}, format="json")
    assert down.status_code == 200 and down.json()["batch"]["quantity"] == 15

    moves = list(StockMovement.objects.order_by("id"))
    assert [(m.quantity_before, m.quantity_change, m.quantity_after) for m in moves] == [(20, 5, 25), (25, -10, 15)]
    assert all(m.created_by_id == admin_a.pk and m.branch_id == branch_a.pk for m in moves)
    assert moves[1].reason == "Damaged"
    batch.refresh_from_db()
    assert batch.quantity == 15


def test_adjust_below_zero_is_409_and_changes_nothing(admin_a_client, branch_a):
    batch = BatchFactory(branch=branch_a, quantity=3)
    response = admin_a_client.post(
        f"{BATCH_URL}{batch.pk}/adjust/", {"quantity_change": -4, "reason": "Oops"}, format="json"
    )
    assert response.status_code == 409
    assert error_code(response) == "insufficient_stock"
    assert response.json()["error"]["details"]["available"] == 3
    batch.refresh_from_db()
    assert batch.quantity == 3 and not StockMovement.objects.exists()


def test_adjust_to_exactly_zero_is_allowed(admin_a_client, branch_a):
    batch = BatchFactory(branch=branch_a, quantity=3)
    response = admin_a_client.post(
        f"{BATCH_URL}{batch.pk}/adjust/", {"quantity_change": -3, "reason": "Expired write-off"}, format="json"
    )
    assert response.status_code == 200 and response.json()["batch"]["quantity"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"quantity_change": 0, "reason": "noop"},
        {"quantity_change": 1},
        {"quantity_change": 1, "reason": ""},
        {"quantity_change": 1, "reason": "   "},
        {"quantity_change": "abc", "reason": "x"},
        {"reason": "x"},
    ],
)
def test_adjust_validation_errors(admin_a_client, branch_a, body):
    batch = BatchFactory(branch=branch_a)
    response = admin_a_client.post(f"{BATCH_URL}{batch.pk}/adjust/", body, format="json")
    assert response.status_code == 400
    assert not StockMovement.objects.exists()


def test_service_rejects_non_integer_and_zero_changes(admin_a, branch_a):
    from apps.core.exceptions import BusinessValidationError

    batch = BatchFactory(branch=branch_a)
    for bad in (0, 1.5, True, None):
        with pytest.raises(BusinessValidationError):
            services.adjust_stock(user=admin_a, batch=batch, quantity_change=bad, reason="x")


def test_service_refuses_user_without_branch_access(admin_b, branch_a):
    from rest_framework.exceptions import PermissionDenied

    batch = BatchFactory(branch=branch_a)
    with pytest.raises(PermissionDenied):
        services.adjust_stock(user=admin_b, batch=batch, quantity_change=1, reason="sneaky")
    batch.refresh_from_db()
    assert batch.quantity == 100


# ------------------------------------------------------------------ DB-level guards
def test_db_check_constraint_blocks_negative_stock(branch_a):
    batch = BatchFactory(branch=branch_a, quantity=2)
    with pytest.raises(IntegrityError), transaction.atomic():
        InventoryBatch.objects.filter(pk=batch.pk).update(quantity=-1)
    batch.refresh_from_db()
    assert batch.quantity == 2


def test_db_unique_constraint_on_branch_medicine_batch(branch_a):
    batch = BatchFactory(branch=branch_a)
    with pytest.raises(IntegrityError), transaction.atomic():
        BatchFactory(branch=branch_a, medicine=batch.medicine, batch_number=batch.batch_number)


def test_db_blocks_inconsistent_ledger_row(admin_a, branch_a):
    batch = BatchFactory(branch=branch_a)
    with pytest.raises(IntegrityError), transaction.atomic():
        StockMovement.objects.create(
            batch=batch, branch=branch_a, medicine=batch.medicine,
            movement_type="ADJUSTMENT", quantity_change=5, quantity_before=10,
            quantity_after=99, created_by=admin_a,
        )  # fmt: skip


# ------------------------------------------------------------------ ledger immutability
def _movement(admin_a, branch_a):
    batch = BatchFactory(branch=branch_a, quantity=10)
    _, movement = services.adjust_stock(user=admin_a, batch=batch, quantity_change=1, reason="seed")
    return movement


def test_ledger_orm_blocks_save_delete_and_bulk_ops(admin_a, branch_a):
    movement = _movement(admin_a, branch_a)
    movement.reason = "tampered"
    with pytest.raises(LedgerImmutableError):
        movement.save()
    with pytest.raises(LedgerImmutableError):
        movement.delete()
    with pytest.raises(LedgerImmutableError):
        StockMovement.objects.all().update(reason="x")
    with pytest.raises(LedgerImmutableError):
        StockMovement.objects.all().delete()
    with pytest.raises(LedgerImmutableError):
        StockMovement.objects.bulk_update([movement], ["reason"])


def test_ledger_database_trigger_blocks_raw_update_and_delete(admin_a, branch_a):
    movement = _movement(admin_a, branch_a)
    for sql in (
        "UPDATE inventory_stockmovement SET reason = 'x' WHERE id = %s",
        "DELETE FROM inventory_stockmovement WHERE id = %s",
    ):
        with pytest.raises(Exception, match="append-only"), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, [movement.pk])
    assert StockMovement.objects.filter(pk=movement.pk, reason="seed").exists()


def test_ledger_has_no_write_endpoints(super_client, admin_a, branch_a):
    movement = _movement(admin_a, branch_a)
    url = f"{MOVE_URL}{movement.pk}/"
    assert super_client.post(MOVE_URL, {}, format="json").status_code == 405
    assert super_client.put(url, {}, format="json").status_code == 405
    assert super_client.patch(url, {}, format="json").status_code == 405
    assert super_client.delete(url).status_code == 405


def test_batch_cannot_be_deleted_while_ledger_references_it(admin_a, branch_a):
    from django.db.models import ProtectedError

    movement = _movement(admin_a, branch_a)
    with pytest.raises(ProtectedError):
        movement.batch.delete()


# ------------------------------------------------------------------ branch isolation
def test_batches_list_is_scoped_to_users_branches(admin_a_client, staff_a_client, super_client, branch_a, branch_b):
    mine = BatchFactory(branch=branch_a)
    theirs = BatchFactory(branch=branch_b)
    assert _ids(admin_a_client.get(BATCH_URL)) == {mine.pk}
    assert _ids(staff_a_client.get(BATCH_URL)) == {mine.pk}
    assert _ids(super_client.get(BATCH_URL)) == {mine.pk, theirs.pk}


def test_other_branch_batch_is_404_for_read_patch_and_adjust(admin_a_client, staff_a_client, branch_b):
    batch = BatchFactory(branch=branch_b)
    url = f"{BATCH_URL}{batch.pk}/"
    assert admin_a_client.get(url).status_code == 404
    assert admin_a_client.patch(url, {"cost_price": "1"}, format="json").status_code == 404
    adjust = admin_a_client.post(f"{url}adjust/", {"quantity_change": 1, "reason": "x"}, format="json")
    assert adjust.status_code == 404
    assert error_code(adjust) == "not_found"
    assert staff_a_client.get(url).status_code == 404
    batch.refresh_from_db()
    assert batch.quantity == 100 and not StockMovement.objects.exists()


def test_batch_filter_by_branch_cannot_escape_scope(admin_a_client, branch_a, branch_b):
    BatchFactory(branch=branch_b)
    assert admin_a_client.get(BATCH_URL, {"branch": branch_b.pk}).status_code == 200
    assert _ids(admin_a_client.get(BATCH_URL, {"branch": branch_b.pk})) == set()


def test_movements_are_scoped_to_users_branches(admin_a_client, staff_a_client, admin_a, admin_b, branch_a, branch_b):
    mine = _movement(admin_a, branch_a)
    theirs = _movement(admin_b, branch_b)
    assert _ids(admin_a_client.get(MOVE_URL)) == {mine.pk}
    assert _ids(staff_a_client.get(MOVE_URL)) == {mine.pk}  # staff may read their branch's ledger
    assert admin_a_client.get(f"{MOVE_URL}{theirs.pk}/").status_code == 404
    assert staff_a_client.get(f"{MOVE_URL}{theirs.pk}/").status_code == 404


def test_super_admin_sees_all_movements(super_client, admin_a, admin_b, branch_a, branch_b):
    a, b = _movement(admin_a, branch_a), _movement(admin_b, branch_b)
    assert _ids(super_client.get(MOVE_URL)) == {a.pk, b.pk}


# ------------------------------------------------------------------ filters
def test_batch_filters_medicine_expired_and_in_stock(admin_a_client, branch_a):
    med = MedicineFactory()
    fresh = BatchFactory(branch=branch_a, medicine=med, expiry_date=future_date(100))
    stale = BatchFactory(branch=branch_a, medicine=med, expiry_date=past_date(2))
    empty = BatchFactory(branch=branch_a, medicine=med, quantity=0)
    assert _ids(admin_a_client.get(BATCH_URL, {"expired": "true"})) == {stale.pk}
    assert _ids(admin_a_client.get(BATCH_URL, {"expired": "false"})) == {fresh.pk, empty.pk}
    assert _ids(admin_a_client.get(BATCH_URL, {"in_stock": "false"})) == {empty.pk}
    assert _ids(admin_a_client.get(BATCH_URL, {"medicine": med.pk})) == {fresh.pk, stale.pk, empty.pk}


def test_batch_is_expired_flag_in_response(admin_a_client, branch_a):
    stale = BatchFactory(branch=branch_a, expiry_date=past_date(1))
    assert admin_a_client.get(f"{BATCH_URL}{stale.pk}/").json()["is_expired"] is True


def test_movement_filters_by_type_medicine_and_date(admin_a_client, admin_a, branch_a):
    med = MedicineFactory()
    batch = BatchFactory(branch=branch_a, medicine=med, quantity=10)
    other = BatchFactory(branch=branch_a, quantity=10)
    services.adjust_stock(user=admin_a, batch=batch, quantity_change=1, reason="a")
    services.adjust_stock(user=admin_a, batch=other, quantity_change=1, reason="b")
    assert len(admin_a_client.get(MOVE_URL, {"medicine": med.pk}).json()["results"]) == 1
    assert len(admin_a_client.get(MOVE_URL, {"movement_type": "ADJUSTMENT"}).json()["results"]) == 2
    assert admin_a_client.get(MOVE_URL, {"movement_type": "SALE"}).json()["count"] == 0
    today = str(future_date(0))
    assert admin_a_client.get(MOVE_URL, {"date_from": today, "date_to": today}).json()["count"] == 2
    assert admin_a_client.get(MOVE_URL, {"date_from": str(future_date(1))}).json()["count"] == 0


# ------------------------------------------------------------------ query counts
def test_batch_and_movement_lists_have_no_n_plus_one(admin_a_client, admin_a, branch_a, django_assert_max_num_queries):
    for _ in range(5):
        services.adjust_stock(user=admin_a, batch=BatchFactory(branch=branch_a), quantity_change=1, reason="n")
    with django_assert_max_num_queries(6):
        assert admin_a_client.get(BATCH_URL).status_code == 200
    with django_assert_max_num_queries(6):
        assert admin_a_client.get(MOVE_URL).status_code == 200
