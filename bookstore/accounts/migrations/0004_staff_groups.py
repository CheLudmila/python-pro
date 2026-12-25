from django.db import migrations

CRUD = ("add", "change", "delete", "view")
GROUPS = {
    # Created by 0002; the group gets the rest of the catalog.
    "Catalog editors": {
        "book": CRUD, "author": CRUD, "publisher": CRUD, "category": CRUD, "review": ("change", "view"),
        "stockmovement": ("view",),
    },
    "Order managers": {
        "order": ("change", "view", "ship", "cancel"), "orderitem": ("view",), "orderstatushistory": ("view",),
        "deliverymethod": CRUD, "promocode": CRUD, "review": ("change", "view"), "stockmovement": ("view",),
        "book": ("view",),
    },
    "Warehouse": {
        "order": ("change", "view", "ship"), "orderitem": ("view",), "orderstatushistory": ("view",),
        "stockmovement": ("view",), "book": ("view",),
    },
}
NAMES = {
    "ship_order": "Can ship and deliver orders",
    "cancel_order": "Can cancel any order, also a paid one",
    "view_sales_report": "Can view the sales report",
}
VERBOSE = {
    "deliverymethod": "Delivery method", "promocode": "Promo code", "stockmovement": "Stock movement",
    "orderitem": "Order item", "orderstatushistory": "Status change",
}


def create_groups(apps, schema_editor):
    """Permissions are normally created after all migrations, so the needed ones are created here."""
    db = schema_editor.connection.alias
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    for group_name, rights in GROUPS.items():
        group, _ = Group.objects.using(db).get_or_create(name=group_name)
        wanted = [(model, f"{action}_{model}") for model, actions in rights.items() for action in actions]
        if group_name == "Order managers":
            wanted.append(("order", "view_sales_report"))
        for model, codename in wanted:
            content_type, _ = ContentType.objects.using(db).get_or_create(app_label="catalog", model=model)
            name = NAMES.get(codename) or f"Can {codename.split('_')[0]} {VERBOSE.get(model, model.capitalize())}"
            permission, _ = Permission.objects.using(db).get_or_create(
                content_type=content_type, codename=codename, defaults={"name": name},
            )
            group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_address_unique_email"),
        ("catalog", "0013_staff_permissions"),
    ]

    operations = [
        # Keep memberships and permission changes made in admin on rollback.
        migrations.RunPython(create_groups, migrations.RunPython.noop),
    ]
