import datetime
from decimal import Decimal

import factory
from django.utils import timezone
from factory.django import DjangoModelFactory

from apps.accounts.models import User
from apps.branches.models import Branch
from apps.core.constants import Role
from apps.inventory.models import InventoryBatch
from apps.medicines.models import Category, Medicine

DEFAULT_PASSWORD = "S3cure-pass-123"


class BranchFactory(DjangoModelFactory):
    class Meta:
        model = Branch

    name = factory.Sequence(lambda n: f"Branch {n}")
    code = factory.Sequence(lambda n: f"B{n:03d}")
    address = "1 Main Street"
    phone = "0000000"
    is_active = True


class UserFactory(DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user{n}")
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.com")
    role = Role.STAFF
    is_active = True

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        password = kwargs.pop("password", DEFAULT_PASSWORD)
        return model_class.objects.create_user(*args, password=password, **kwargs)

    @factory.post_generation
    def branches(self, create, extracted, **kwargs):
        if create and extracted:
            self.branches.set(extracted)


class CategoryFactory(DjangoModelFactory):
    class Meta:
        model = Category

    name = factory.Sequence(lambda n: f"Category {n}")


class MedicineFactory(DjangoModelFactory):
    class Meta:
        model = Medicine

    name = factory.Sequence(lambda n: f"Medicine {n}")
    generic_name = factory.LazyAttribute(lambda o: f"generic {o.name}")
    category = factory.SubFactory(CategoryFactory)
    sku = factory.Sequence(lambda n: f"SKU{n:05d}")
    price = Decimal("10.00")
    is_active = True


class BatchFactory(DjangoModelFactory):
    """Creates a batch row directly (no ledger entry); use services for ledger-aware setup."""

    class Meta:
        model = InventoryBatch

    branch = factory.SubFactory(BranchFactory)
    medicine = factory.SubFactory(MedicineFactory)
    batch_number = factory.Sequence(lambda n: f"LOT{n:05d}")
    expiry_date = factory.LazyFunction(lambda: future_date(365))
    quantity = 100
    cost_price = Decimal("5.00")


def future_date(days=365):
    return timezone.localdate() + datetime.timedelta(days=days)


def past_date(days=1):
    return timezone.localdate() - datetime.timedelta(days=days)
