from django.db import migrations

VERBOSE = {"promotion": "Promotion", "loyaltytier": "Loyalty discount tier"}


def add_permissions(apps, schema_editor):
    """Permissions are normally created after all migrations, so the needed ones are created here."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    group, _ = Group.objects.using(db).get_or_create(name="Order managers")
    for model, verbose_name in VERBOSE.items():
        content_type, _ = ContentType.objects.using(db).get_or_create(app_label="catalog", model=model)
        for action in ("add", "change", "delete", "view"):
            permission, _ = Permission.objects.using(db).get_or_create(
                content_type=content_type, codename=f"{action}_{model}",
                defaults={"name": f"Can {action} {verbose_name}"},
            )
            group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_return_permissions"),
        ("catalog", "0017_promotions_loyalty"),
    ]

    operations = [
        # Keep permission changes made in admin on rollback.
        migrations.RunPython(add_permissions, migrations.RunPython.noop),
    ]
