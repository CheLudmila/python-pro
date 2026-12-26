from django.db import migrations

PERMISSIONS = {
    "lot": ("Lot", ("add", "change", "delete", "view")),
    "participant": ("Participant", ("view",)),
    "bid": ("Bid", ("view",)),
}


def add_permissions(apps, schema_editor):
    """Order managers run the auctions; permissions are normally created after all migrations."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    group, _ = Group.objects.using(db).get_or_create(name="Order managers")
    for model, (verbose_name, actions) in PERMISSIONS.items():
        content_type, _ = ContentType.objects.using(db).get_or_create(app_label="auctions", model=model)
        for action in actions:
            permission, _ = Permission.objects.using(db).get_or_create(
                content_type=content_type, codename=f"{action}_{model}",
                defaults={"name": f"Can {action} {verbose_name}"},
            )
            group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0010_bonus_permissions"),
        ("auctions", "0001_initial"),
    ]

    operations = [
        # Keep permission changes made in admin on rollback.
        migrations.RunPython(add_permissions, migrations.RunPython.noop),
    ]
