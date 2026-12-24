import uuid

import django.core.validators
from decimal import Decimal
from django.db import migrations, models


def populate_refund_transaction_ids(apps, schema_editor):
    Refund = apps.get_model("payments", "Refund")
    database = schema_editor.connection.alias

    for refund in (
        Refund.objects.using(database)
        .filter(refund_trans_id__isnull=True)
        .iterator()
    ):
        refund.refund_trans_id = uuid.uuid4()
        refund.save(
            using=database,
            update_fields=["refund_trans_id"],
        )


class Migration(migrations.Migration):

    dependencies = [
        ("payments", "0008_payment_session_creation_started_at_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="refund",
            name="failure_reason",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="refund",
            name="gateway_status",
            field=models.CharField(blank=True, default="", max_length=50),
        ),
        migrations.AddField(
            model_name="refund",
            name="processed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refund",
            name="refund_trans_id",
            field=models.UUIDField(
                blank=True,
                null=True,
                editable=False,
            ),
        ),
        migrations.RunPython(
            populate_refund_transaction_ids,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="refund",
            name="refund_trans_id",
            field=models.UUIDField(
                default=uuid.uuid4,
                editable=False,
                unique=True,
            ),
        ),
        migrations.AlterField(
            model_name="refund",
            name="amount",
            field=models.DecimalField(
                decimal_places=2,
                max_digits=12,
                validators=[
                    django.core.validators.MinValueValidator(
                        Decimal("0.01")
                    )
                ],
            ),
        ),
    ]
