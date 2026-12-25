import re
from functools import lru_cache

from django.apps import AppConfig
from django.contrib.auth.signals import user_logged_in
from django.db.backends.signals import connection_created
from django.db.models.signals import post_delete, post_save


@lru_cache(maxsize=256)
def _like_regex(pattern, escape):
    parts, chars = [], iter(pattern)
    for char in chars:
        if char == escape:
            parts.append(re.escape(next(chars, "")))
        else:
            parts.append({"%": ".*", "_": "."}.get(char) or re.escape(char))
    return re.compile("".join(parts), re.IGNORECASE | re.DOTALL)


def _unicode_like(pattern, value, escape):
    if pattern is None or value is None:
        return None
    return _like_regex(str(pattern), escape).fullmatch(str(value)) is not None


def use_unicode_like(sender, connection, **kwargs):
    """SQLite's own LIKE ignores case for ASCII only, so "кобзар" would not find "Кобзар"."""
    if connection.vendor == "sqlite":
        connection.connection.create_function("like", 3, _unicode_like, deterministic=True)


class CatalogConfig(AppConfig):
    name = "catalog"

    def ready(self):
        from .bonuses import review_deleted, review_saved
        from .cart import merge_session_cart
        from .news import merge_closed_news
        from .stock_alerts import stock_moved

        user_logged_in.connect(merge_session_cart, dispatch_uid="catalog.merge_session_cart")
        user_logged_in.connect(merge_closed_news, dispatch_uid="catalog.merge_closed_news")
        connection_created.connect(use_unicode_like, dispatch_uid="catalog.use_unicode_like")
        post_save.connect(review_saved, sender="catalog.Review", dispatch_uid="catalog.review_saved")
        post_delete.connect(review_deleted, sender="catalog.Review", dispatch_uid="catalog.review_deleted")
        post_save.connect(stock_moved, sender="catalog.StockMovement", dispatch_uid="catalog.stock_moved")
