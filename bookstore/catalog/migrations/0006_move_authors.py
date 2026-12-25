from django.db import migrations


def text_to_authors(apps, schema_editor):
    """One text value becomes one author: "Surname, Name" and "A, B" cannot be told apart safely."""
    db = schema_editor.connection.alias
    Author = apps.get_model("catalog", "Author")
    Book = apps.get_model("catalog", "Book")
    authors = {}
    for book in Book.objects.using(db).only("pk", "author").iterator():
        name = " ".join(book.author.split())
        if not name:
            continue
        if name not in authors:
            authors[name] = Author.objects.using(db).create(name=name)
        book.authors.add(authors[name])


def authors_to_text(apps, schema_editor):
    db = schema_editor.connection.alias
    Book = apps.get_model("catalog", "Book")
    for book in Book.objects.using(db).prefetch_related("authors"):
        names = ", ".join(sorted(author.name for author in book.authors.all()))
        Book.objects.using(db).filter(pk=book.pk).update(author=names[:255])


def extend_catalog_editors(apps, schema_editor):
    """Editors manage authors and publishers as well as books."""
    db = schema_editor.connection.alias
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    editors, _ = Group.objects.using(db).get_or_create(name="Catalog editors")
    for model in ("author", "publisher"):
        content_type, _ = ContentType.objects.using(db).get_or_create(app_label="catalog", model=model)
        for action in ("add", "change", "delete"):
            permission, _ = Permission.objects.using(db).get_or_create(
                content_type=content_type, codename=f"{action}_{model}",
                defaults={"name": f"Can {action} {model}"},
            )
            editors.permissions.add(permission)


class Migration(migrations.Migration):
    """Step 2 of 3, separate from the schema changes: PostgreSQL cannot mix them in one transaction."""

    dependencies = [
        ("catalog", "0005_authors_publishers_book_details"),
        ("accounts", "0002_catalog_editors"),
    ]

    operations = [
        migrations.RunPython(text_to_authors, authors_to_text),
        migrations.RunPython(extend_catalog_editors, migrations.RunPython.noop),
    ]
