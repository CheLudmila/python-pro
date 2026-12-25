from django.db import migrations


class Migration(migrations.Migration):
    """Step 3 of 3: the text column is no longer needed."""

    dependencies = [
        ("catalog", "0006_move_authors"),
    ]

    operations = [
        migrations.RemoveField(model_name="book", name="author"),
    ]
