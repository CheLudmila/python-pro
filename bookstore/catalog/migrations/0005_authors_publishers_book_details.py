import django.core.validators
import django.db.models.deletion
from django.db import migrations, models

import catalog.fields
import catalog.models


class Migration(migrations.Migration):
    """Step 1 of 3: new tables and columns next to the old text column ``Book.author``."""

    dependencies = [
        ("catalog", "0004_cart_cartitem"),
    ]

    operations = [
        migrations.CreateModel(
            name="Author",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(db_index=True, max_length=255, verbose_name="Full name")),
                ("bio", models.TextField(blank=True, verbose_name="Biography")),
            ],
            options={"verbose_name": "Author", "verbose_name_plural": "Authors", "ordering": ["name", "pk"]},
        ),
        migrations.CreateModel(
            name="Publisher",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=255, unique=True, verbose_name="Name")),
                ("description", models.TextField(blank=True, verbose_name="Description")),
                ("website", models.URLField(blank=True, verbose_name="Website")),
            ],
            options={
                "verbose_name": "Publisher", "verbose_name_plural": "Publishers", "ordering": ["name", "pk"],
            },
        ),
        migrations.AddField(
            model_name="book",
            name="authors",
            field=models.ManyToManyField(related_name="books", to="catalog.author", verbose_name="Authors"),
        ),
        migrations.AddField(
            model_name="book",
            name="publisher",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name="books", to="catalog.publisher", verbose_name="Publisher",
            ),
        ),
        migrations.AddField(
            model_name="book",
            name="isbn",
            field=catalog.fields.ISBNField(
                blank=True, max_length=13, null=True, unique=True, verbose_name="ISBN",
            ),
        ),
        migrations.AddField(
            model_name="book",
            name="year",
            field=models.PositiveSmallIntegerField(
                blank=True, null=True, verbose_name="Publication year",
                validators=[
                    django.core.validators.MinValueValidator(1450),
                    catalog.models.validate_publication_year,
                ],
            ),
        ),
        migrations.AddField(
            model_name="book",
            name="language",
            field=models.CharField(
                blank=True, max_length=2, verbose_name="Language",
                choices=[
                    ("uk", "Ukrainian"), ("en", "English"), ("pl", "Polish"), ("de", "German"), ("fr", "French"),
                ],
            ),
        ),
        migrations.AddField(
            model_name="book",
            name="pages",
            field=models.PositiveIntegerField(
                blank=True, null=True, verbose_name="Number of pages",
                validators=[django.core.validators.MinValueValidator(1)],
            ),
        ),
        migrations.AddField(
            model_name="book",
            name="cover",
            field=models.ImageField(
                blank=True, upload_to="covers/", verbose_name="Cover",
                validators=[catalog.models.validate_cover_size],
            ),
        ),
        # Lets the last step be rolled back: the restored column needs a value for existing rows.
        migrations.AlterField(
            model_name="book",
            name="author",
            field=models.CharField(default="", max_length=255, verbose_name="Author"),
        ),
    ]
