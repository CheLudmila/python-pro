from django.db import migrations

GROUPS = {
    "Order managers": ("view_returnrequest", "view_returnitem", "decide_returnrequest"),
    "Warehouse": ("view_returnrequest", "view_returnitem", "receive_returnrequest"),
}
NAMES = {
    "view_returnrequest": "Can view Return",
    "view_returnitem": "Can view Returned book",
    "decide_returnrequest": "Can approve and reject returns",
    "receive_returnrequest": "Can receive returned books",
}


def add_permissions(apps, schema_editor):
    """Permissions are normally created after all migrations, so the needed ones are created here."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    for group_name, codenames in GROUPS.items():
        group, _ = Group.objects.using(db).get_or_create(name=group_name)
        for codename in codenames:
            content_type, _ = ContentType.objects.using(db).get_or_create(
                app_label="catalog", model=codename.split("_")[1],
            )
            permission, _ = Permission.objects.using(db).get_or_create(
                content_type=content_type, codename=codename, defaults={"name": NAMES[codename]},
            )
            group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_staff_groups"),
        ("catalog", "0014_returns"),
    ]

    operations = [
        # Keep permission changes made in admin on rollback.
        migrations.RunPython(add_permissions, migrations.RunPython.noop),
    ]
