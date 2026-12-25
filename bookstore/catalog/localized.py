"""Texts kept in the database in two languages: ``name`` in Ukrainian and ``name_en`` in English.

Interface texts are translated by gettext; these are typed by the staff, so each has its own field.
An empty English text is replaced with the Ukrainian one.
"""

from django.db.models import F, Value
from django.db.models.functions import Coalesce, NullIf
from django.utils.translation import get_language


def local(obj, field):
    """The text of ``field`` in the current language."""
    english = getattr(obj, f"{field}_en") if get_language() == "en" else ""
    return english or getattr(obj, field)


def local_order(field):
    """The same choice for ``order_by``, so an English list is sorted by its English texts."""
    return Coalesce(NullIf(F(f"{field}_en"), Value("")), F(field)) if get_language() == "en" else F(field)
