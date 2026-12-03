import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0001_initial"),
        ("inventory", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockmovement",
            name="invoice_item",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="stock_movements",
                to="billing.invoiceitem",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.UniqueConstraint(
                condition=models.Q(("movement_type", "SALE")),
                fields=("invoice_item", "batch"),
                name="uniq_sale_movement_per_item_batch",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.UniqueConstraint(
                condition=models.Q(("movement_type", "VOID_RETURN")),
                fields=("invoice_item", "batch"),
                name="uniq_void_movement_per_item_batch",
            ),
        ),
        migrations.AddConstraint(
            model_name="stockmovement",
            constraint=models.CheckConstraint(
                condition=models.Q(("movement_type__in", ["SALE", "VOID_RETURN"]), _negated=True)
                | models.Q(("invoice_item__isnull", False)),
                name="movement_sale_requires_invoice_item",
            ),
        ),
    ]
