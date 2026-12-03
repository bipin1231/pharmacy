import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

IMMUTABLE_FN = """
CREATE OR REPLACE FUNCTION inventory_stockmovement_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'inventory_stockmovement is append-only (% is not allowed)', TG_OP;
END;
$$ LANGUAGE plpgsql;
"""

IMMUTABLE_TRIGGER = """
CREATE TRIGGER inventory_stockmovement_append_only
BEFORE UPDATE OR DELETE ON inventory_stockmovement
FOR EACH ROW EXECUTE FUNCTION inventory_stockmovement_block_mutation();
"""

DROP_TRIGGER = (
    "DROP TRIGGER IF EXISTS inventory_stockmovement_append_only ON inventory_stockmovement;"
)
DROP_FUNCTION = "DROP FUNCTION IF EXISTS inventory_stockmovement_block_mutation();"


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("branches", "0001_initial"),
        ("medicines", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="InventoryBatch",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("batch_number", models.CharField(max_length=64)),
                ("expiry_date", models.DateField()),
                ("quantity", models.IntegerField(default=0)),
                (
                    "cost_price",
                    models.DecimalField(decimal_places=2, default=0, max_digits=12),
                ),
                ("received_at", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="batches",
                        to="branches.branch",
                    ),
                ),
                (
                    "medicine",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="batches",
                        to="medicines.medicine",
                    ),
                ),
            ],
            options={
                "ordering": ["expiry_date", "id"],
            },
        ),
        migrations.CreateModel(
            name="StockMovement",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "movement_type",
                    models.CharField(
                        choices=[
                            ("PURCHASE", "Purchase"),
                            ("ADJUSTMENT", "Adjustment"),
                            ("SALE", "Sale"),
                            ("VOID_RETURN", "Void return"),
                        ],
                        max_length=20,
                    ),
                ),
                (
                    "quantity_change",
                    models.IntegerField(help_text="Signed delta applied to the batch."),
                ),
                ("quantity_before", models.IntegerField()),
                ("quantity_after", models.IntegerField()),
                ("reason", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "batch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="movements",
                        to="inventory.inventorybatch",
                    ),
                ),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_movements",
                        to="branches.branch",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_movements",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "medicine",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="stock_movements",
                        to="medicines.medicine",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.AddIndex(
            model_name="inventorybatch",
            index=models.Index(
                fields=["branch", "medicine", "expiry_date"], name="inv_batch_branch_med_exp_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="inventorybatch",
            constraint=models.UniqueConstraint(
                fields=("branch", "medicine", "batch_number"),
                name="uniq_batch_per_branch_medicine",
            ),
        ),
        migrations.AddConstraint(
            model_name="inventorybatch",
            constraint=models.CheckConstraint(
                condition=models.Q(("quantity__gte", 0)), name="batch_quantity_non_negative"
            ),
        ),
        migrations.AddConstraint(
            model_name="inventorybatch",
            constraint=models.CheckConstraint(
                condition=models.Q(("cost_price__gte", 0)), name="batch_cost_price_non_negative"
            ),
        ),
        migrations.AddIndex(
            model_name="stockmovement",
            index=models.Index(
                fields=["branch", "medicine", "-created_at"], name="mov_branch_med_created_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("movement_type__in", ["PURCHASE", "ADJUSTMENT", "SALE", "VOID_RETURN"])
                ),
                name="movement_type_valid",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=models.Q(("quantity_change", 0), _negated=True),
                name="movement_change_non_zero",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=models.Q(("quantity_after__gte", 0)), name="movement_after_non_negative"
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("quantity_after", models.F("quantity_before") + models.F("quantity_change"))
                ),
                name="movement_before_after_consistent",
            ),
        ),
        # Ledger immutability enforced by the database as well as the ORM layer.
        # One statement per list item: no reliance on splitting $$-quoted PL/pgSQL.
        migrations.RunSQL(
            sql=[IMMUTABLE_FN, IMMUTABLE_TRIGGER],
            reverse_sql=[DROP_TRIGGER, DROP_FUNCTION],
        ),
    ]
