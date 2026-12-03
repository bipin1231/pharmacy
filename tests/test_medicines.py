import pytest
from django.db import IntegrityError, transaction

from apps.medicines.models import Category, Medicine

from .factories import BatchFactory, CategoryFactory, MedicineFactory, future_date, past_date
from .helpers import error_code

MED_URL = "/api/v1/medicines/"
CAT_URL = "/api/v1/categories/"

pytestmark = pytest.mark.django_db


def _ids(response):
    return [row["id"] for row in response.json()["results"]]


def _payload(category, **overrides):
    data = {"name": "Paracetamol 500mg", "generic_name": "Paracetamol", "category": category.pk,
            "sku": "PARA-500", "price": "3.50", "description": "Pain relief"}
    data.update(overrides)
    return data


# ------------------------------------------------------------------ categories
def test_category_crud_admin_and_readonly_staff(super_client, admin_a_client, staff_a_client):
    created = admin_a_client.post(CAT_URL, {"name": "Antibiotics"}, format="json")
    assert created.status_code == 201
    pk = created.json()["id"]
    assert staff_a_client.get(CAT_URL).status_code == 200
    assert staff_a_client.post(CAT_URL, {"name": "X"}, format="json").status_code == 403
    assert staff_a_client.patch(f"{CAT_URL}{pk}/", {"name": "Y"}, format="json").status_code == 403
    assert super_client.patch(f"{CAT_URL}{pk}/", {"name": "Antivirals"}, format="json").status_code == 200
    assert super_client.delete(f"{CAT_URL}{pk}/").status_code == 204


def test_category_name_unique(admin_a_client):
    CategoryFactory(name="Vitamins")
    assert admin_a_client.post(CAT_URL, {"name": "Vitamins"}, format="json").status_code == 400


def test_category_with_medicines_cannot_be_deleted(super_client):
    med = MedicineFactory()
    response = super_client.delete(f"{CAT_URL}{med.category_id}/")
    assert response.status_code == 409
    assert error_code(response) == "protected_reference"
    assert Category.objects.filter(pk=med.category_id).exists()


# ------------------------------------------------------------------ medicine CRUD / RBAC
def test_admins_create_and_edit_medicines(super_client, admin_a_client):
    cat = CategoryFactory()
    created = admin_a_client.post(MED_URL, _payload(cat), format="json")
    assert created.status_code == 201
    body = created.json()
    assert body["total_quantity"] == 0 and body["nearest_expiry"] is None
    pk = body["id"]

    patched = super_client.patch(f"{MED_URL}{pk}/", {"price": "4.25"}, format="json")
    assert patched.status_code == 200 and patched.json()["price"] == "4.25"


def test_staff_is_read_only_on_medicines(staff_a_client):
    med = MedicineFactory()
    assert staff_a_client.get(MED_URL).status_code == 200
    assert staff_a_client.get(f"{MED_URL}{med.pk}/").status_code == 200
    assert staff_a_client.post(MED_URL, _payload(med.category), format="json").status_code == 403
    assert staff_a_client.patch(f"{MED_URL}{med.pk}/", {"price": "1"}, format="json").status_code == 403
    assert staff_a_client.delete(f"{MED_URL}{med.pk}/").status_code == 403


def test_unauthenticated_is_401(api_client):
    assert api_client.get(MED_URL).status_code == 401


def test_sku_must_be_unique(admin_a_client):
    med = MedicineFactory(sku="DUP-1")
    response = admin_a_client.post(MED_URL, _payload(med.category, sku="DUP-1"), format="json")
    assert response.status_code == 400


def test_negative_price_rejected_by_api(admin_a_client):
    cat = CategoryFactory()
    response = admin_a_client.post(MED_URL, _payload(cat, price="-1.00"), format="json")
    assert response.status_code == 400


def test_negative_price_rejected_by_db_constraint():
    cat = CategoryFactory()
    with pytest.raises(IntegrityError), transaction.atomic():
        Medicine.objects.create(name="x", category=cat, sku="NEG", price=-1)


# ------------------------------------------------------------------ soft delete
def test_delete_is_a_soft_delete(admin_a_client):
    med = MedicineFactory()
    assert admin_a_client.delete(f"{MED_URL}{med.pk}/").status_code == 204
    med.refresh_from_db()
    assert med.is_active is False
    assert med.pk not in _ids(admin_a_client.get(MED_URL))  # hidden from default list
    assert med.pk in _ids(admin_a_client.get(MED_URL, {"is_active": "false"}))
    assert admin_a_client.get(f"{MED_URL}{med.pk}/").status_code == 200  # still addressable


def test_soft_deleted_medicine_with_stock_history_is_preserved(admin_a_client, branch_a):
    batch = BatchFactory(branch=branch_a)
    assert admin_a_client.delete(f"{MED_URL}{batch.medicine_id}/").status_code == 204
    batch.refresh_from_db()
    assert batch.quantity == 100  # nothing cascaded
    reactivated = admin_a_client.patch(f"{MED_URL}{batch.medicine_id}/", {"is_active": True}, format="json")
    assert reactivated.json()["is_active"] is True


def test_hard_delete_blocked_at_db_level_when_referenced(branch_a):
    batch = BatchFactory(branch=branch_a)
    from django.db.models import ProtectedError

    with pytest.raises(ProtectedError):
        batch.medicine.delete()


# ------------------------------------------------------------------ filters / search
def test_search_by_name_generic_and_sku(admin_a_client):
    a = MedicineFactory(name="Amoxicillin", sku="AMX-1", generic_name="amoxi")
    b = MedicineFactory(name="Ibuprofen", sku="IBU-9", generic_name="ibu")
    assert _ids(admin_a_client.get(MED_URL, {"search": "amox"})) == [a.pk]
    assert _ids(admin_a_client.get(MED_URL, {"search": "IBU-9"})) == [b.pk]


def test_filter_by_category(admin_a_client):
    a = MedicineFactory()
    MedicineFactory()  # lives in a different category, so it must not match
    assert _ids(admin_a_client.get(MED_URL, {"category": a.category_id})) == [a.pk]


def test_ordering_by_price(admin_a_client):
    cheap = MedicineFactory(price="1.00")
    dear = MedicineFactory(price="9.00")
    assert _ids(admin_a_client.get(MED_URL, {"ordering": "-price"})) == [dear.pk, cheap.pk]


def test_pagination_envelope(admin_a_client):
    MedicineFactory.create_batch(3)
    body = admin_a_client.get(MED_URL, {"page_size": 2}).json()
    assert body["count"] == 3 and len(body["results"]) == 2 and body["next"]


def test_low_stock_filter(admin_a_client, branch_a):
    low = MedicineFactory()
    high = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=low, quantity=4)
    BatchFactory(branch=branch_a, medicine=high, quantity=50)
    low_ids = _ids(admin_a_client.get(MED_URL, {"low_stock": "true"}))
    assert low.pk in low_ids and high.pk not in low_ids
    assert high.pk in _ids(admin_a_client.get(MED_URL, {"low_stock": "false"}))


def test_medicine_with_no_stock_counts_as_low_stock(admin_a_client):
    empty = MedicineFactory()
    assert empty.pk in _ids(admin_a_client.get(MED_URL, {"low_stock": "true"}))


def test_expiring_within_days_filter(admin_a_client, branch_a):
    soon = MedicineFactory()
    later = MedicineFactory()
    expired_only = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=soon, expiry_date=future_date(10))
    BatchFactory(branch=branch_a, medicine=later, expiry_date=future_date(200))
    BatchFactory(branch=branch_a, medicine=expired_only, expiry_date=past_date(5))
    ids = _ids(admin_a_client.get(MED_URL, {"expiring_within_days": 30}))
    assert ids == [soon.pk]  # expired stock is not "expiring", and `later` is out of range


# ------------------------------------------------------------------ annotated fields
def test_total_quantity_and_nearest_expiry_sum_sellable_batches(admin_a_client, branch_a):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=10, expiry_date=future_date(90))
    BatchFactory(branch=branch_a, medicine=med, quantity=5, expiry_date=future_date(30))
    BatchFactory(branch=branch_a, medicine=med, quantity=99, expiry_date=past_date(3))  # expired
    BatchFactory(branch=branch_a, medicine=med, quantity=0, expiry_date=future_date(5))  # empty
    row = admin_a_client.get(f"{MED_URL}{med.pk}/").json()
    assert row["total_quantity"] == 15
    assert row["nearest_expiry"] == str(future_date(30))


def test_annotations_are_scoped_to_callers_branches(
    super_client, admin_a_client, admin_b_client, branch_a, branch_b
):
    med = MedicineFactory()
    BatchFactory(branch=branch_a, medicine=med, quantity=7, expiry_date=future_date(60))
    BatchFactory(branch=branch_b, medicine=med, quantity=20, expiry_date=future_date(20))
    a = admin_a_client.get(f"{MED_URL}{med.pk}/").json()
    b = admin_b_client.get(f"{MED_URL}{med.pk}/").json()
    everyone = super_client.get(f"{MED_URL}{med.pk}/").json()
    assert (a["total_quantity"], a["nearest_expiry"]) == (7, str(future_date(60)))
    assert (b["total_quantity"], b["nearest_expiry"]) == (20, str(future_date(20)))
    assert (everyone["total_quantity"], everyone["nearest_expiry"]) == (27, str(future_date(20)))


def test_annotated_fields_are_read_only(admin_a_client):
    cat = CategoryFactory()
    response = admin_a_client.post(MED_URL, _payload(cat, total_quantity=500, nearest_expiry="2030-01-01"), format="json")
    assert response.status_code == 201
    assert response.json()["total_quantity"] == 0


def test_medicine_list_has_no_n_plus_one(admin_a_client, branch_a, django_assert_max_num_queries):
    for _ in range(5):
        BatchFactory(branch=branch_a)
    with django_assert_max_num_queries(8):
        assert admin_a_client.get(MED_URL).status_code == 200
