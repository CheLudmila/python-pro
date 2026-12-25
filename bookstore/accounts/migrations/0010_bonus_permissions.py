from django.db import migrations

VERBOSE = {"bonus": "Bonus", "bonususe": "Used bonus"}


def add_permissions(apps, schema_editor):
    """Order managers may look at bonuses; permissions are normally created after all migrations."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    group, _ = Group.objects.using(db).get_or_create(name="Order managers")
    for model, verbose_name in VERBOSE.items():
        content_type, _ = ContentType.objects.using(db).get_or_create(app_label="catalog", model=model)
        permission, _ = Permission.objects.using(db).get_or_create(
            content_type=content_type, codename=f"view_{model}", defaults={"name": f"Can view {verbose_name}"},
        )
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0009_birth_date"),
        ("catalog", "0021_bonuses"),
    ]

    operations = [
        # Keep permission changes made in admin on rollback.
        migrations.RunPython(add_permissions, migrations.RunPython.noop),
    ]
