from django.db import migrations

NAMES = {
    "view_refund": "Can view Refund",
    "handle_refund": "Can retry failed refunds and mark them as made by hand",
}


def add_permissions(apps, schema_editor):
    """Order managers handle refunds; permissions are normally created after all migrations."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    group, _ = Group.objects.using(db).get_or_create(name="Order managers")
    content_type, _ = ContentType.objects.using(db).get_or_create(app_label="catalog", model="refund")
    for codename, name in NAMES.items():
        permission, _ = Permission.objects.using(db).get_or_create(
            content_type=content_type, codename=codename, defaults={"name": name},
        )
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0011_auction_permissions"),
        ("catalog", "0023_refunds"),
    ]

    operations = [
        # Keep permission changes made in admin on rollback.
        migrations.RunPython(add_permissions, migrations.RunPython.noop),
    ]
