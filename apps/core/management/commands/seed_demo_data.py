"""Seed realistic demo data: 2 branches, one user per role, categories, medicines, batches.

Idempotent: running it twice does not duplicate rows or stock. Stock is received through
``receive_batch`` so every batch has its PURCHASE ledger entry.
"""

import datetime
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.branches.models import Branch
from apps.core.constants import Role
from apps.inventory.models import InventoryBatch
from apps.inventory.services import receive_batch
from apps.medicines.models import Category, Medicine

DEMO_PASSWORD = "Demo-pass-123"

BRANCHES = [
    {"code": "KTM", "name": "Kathmandu Central", "address": "New Road, Kathmandu", "phone": "01-4000001"},
    {"code": "PKR", "name": "Pokhara Lakeside", "address": "Lakeside, Pokhara", "phone": "061-500002"},
]

USERS = [  # username, role, branch codes
    ("superadmin", Role.SUPER_ADMIN, []),
    ("admin_ktm", Role.BRANCH_ADMIN, ["KTM"]),
    ("admin_pkr", Role.BRANCH_ADMIN, ["PKR"]),
    ("staff_ktm", Role.STAFF, ["KTM"]),
    ("staff_pkr", Role.STAFF, ["PKR"]),
]

CATALOG = {  # category -> [(sku, name, generic, price)]
    "Analgesics": [
        ("PARA-500", "Paracetamol 500mg", "Paracetamol", "3.50"),
        ("IBU-400", "Ibuprofen 400mg", "Ibuprofen", "5.25"),
    ],
    "Antibiotics": [
        ("AMX-500", "Amoxicillin 500mg", "Amoxicillin", "12.00"),
        ("AZI-250", "Azithromycin 250mg", "Azithromycin", "18.75"),
    ],
    "Vitamins": [
        ("VITC-1000", "Vitamin C 1000mg", "Ascorbic acid", "8.40"),
        ("VITD-60K", "Vitamin D3 60000 IU", "Cholecalciferol", "22.10"),
    ],
    "Antacids": [("OMEP-20", "Omeprazole 20mg", "Omeprazole", "6.90")],
}

# (sku, batch suffix, days until expiry, quantity) per branch; includes near-expiry batches,
# a low-stock medicine and a medicine with two batches so the filters and FEFO are easy to try.
# (Already-expired stock cannot be received through the service, so none is seeded.)
STOCK = [
    ("PARA-500", "A", 20, 40), ("PARA-500", "B", 240, 200), ("IBU-400", "A", 300, 120),
    ("AMX-500", "A", 25, 8), ("AMX-500", "B", 180, 30), ("AZI-250", "A", 365, 60),
    ("VITC-1000", "A", 400, 90), ("VITD-60K", "A", 12, 6), ("OMEP-20", "A", 150, 75),
]  # fmt: skip


class Command(BaseCommand):
    help = "Seed demo branches, users (one per role), categories, medicines and stock batches."

    @transaction.atomic
    def handle(self, *args, **options):
        branches = {}
        for spec in BRANCHES:
            branch, _ = Branch.objects.get_or_create(code=spec["code"], defaults=spec)
            branches[spec["code"]] = branch

        users = {}
        for username, role, codes in USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"role": role, "email": f"{username}@example.com", "is_staff": role == Role.SUPER_ADMIN,
                          "is_superuser": role == Role.SUPER_ADMIN},
            )  # fmt: skip
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            user.branches.set([branches[c] for c in codes])
            users[username] = user

        medicines = {}
        for category_name, items in CATALOG.items():
            category, _ = Category.objects.get_or_create(name=category_name)
            for sku, name, generic, price in items:
                medicine, _ = Medicine.objects.get_or_create(
                    sku=sku,
                    defaults={"name": name, "generic_name": generic, "category": category, "price": Decimal(price)},
                )
                medicines[sku] = medicine

        today = timezone.localdate()
        received = 0
        for code in branches:
            for sku, suffix, days, quantity in STOCK:
                batch_number = f"{sku}-{code}-{suffix}"
                if InventoryBatch.objects.filter(
                    branch=branches[code], medicine=medicines[sku], batch_number=batch_number
                ).exists():
                    continue
                receive_batch(
                    user=users["superadmin"],
                    branch=branches[code],
                    medicine=medicines[sku],
                    batch_number=batch_number,
                    expiry_date=today + datetime.timedelta(days=days),
                    quantity=quantity,
                    cost_price=(medicines[sku].price * Decimal("0.6")).quantize(Decimal("0.01")),
                )
                received += 1

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {len(branches)} branches, {len(users)} users, {len(medicines)} medicines, "
            f"{received} new batches."
        ))  # fmt: skip
        self.stdout.write(f"Demo password for every user: {DEMO_PASSWORD}")
        self.stdout.write("Users: " + ", ".join(u for u, _, _ in USERS))
