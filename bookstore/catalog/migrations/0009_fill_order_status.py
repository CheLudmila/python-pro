from django.db import migrations


def fill(apps, schema_editor):
    """Paid orders get the matching status; every old order gets a history with its known dates."""
    db = schema_editor.connection.alias
    Order = apps.get_model("catalog", "Order")
    History = apps.get_model("catalog", "OrderStatusHistory")
    Order.objects.using(db).filter(paid_at__isnull=False).update(status="paid")
    rows = []
    for order in Order.objects.using(db).iterator():
        rows.append(History(order_id=order.pk, status="new", created_at=order.created_at, user_id=order.user_id))
        if order.paid_at:
            rows.append(History(order_id=order.pk, status="paid", created_at=order.paid_at))
    History.objects.using(db).bulk_create(rows, batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0008_order_status_history_stock"),
    ]

    operations = [
        # Rolling back drops the new column and tables, so there is nothing to undo here.
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
