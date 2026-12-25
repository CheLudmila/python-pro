"""Shop news: shown under the header until the visitor closes them.

What a customer has closed is kept in the database and works on every device; a guest's choice is kept
in the session and moves to the account at login.
"""

from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import ListView

from .models import ClosedNews, News

SESSION_KEY = "closed_news"
SHOWN = 3  # more would push the page itself out of sight


def with_closed(news, user):
    """Add ``closed``: whether the user has closed each of the news."""
    return news.annotate(closed=Exists(ClosedNews.objects.filter(news=OuterRef("pk"), user_id=user.pk)))


def open_news(request):
    """The newest running news the visitor has not closed yet."""
    news = News.objects.running()
    if request.user.is_authenticated:
        news = with_closed(news, request.user).filter(closed=False)
    else:
        news = news.exclude(pk__in=request.session.get(SESSION_KEY, []))
    return news[:SHOWN]


def close(user, news):
    ClosedNews.objects.get_or_create(user=user, news=news)


@require_POST
def news_close(request, pk):
    """POST: never show this news to the visitor again; closing it twice is not an error."""
    news = get_object_or_404(News.objects.published(), pk=pk)
    if request.user.is_authenticated:
        close(request.user, news)
    else:
        closed = request.session.get(SESSION_KEY, [])
        if news.pk not in closed:
            request.session[SESSION_KEY] = [*closed, news.pk]
    url = request.POST.get("next", "")
    allowed = url_has_allowed_host_and_scheme(url, {request.get_host()}, require_https=request.is_secure())
    return redirect(url if allowed else reverse("catalog:news_list"))


def merge_closed_news(sender, request, user, **kwargs):
    """After login the news closed by the guest stay closed for the user."""
    closed = request.session.pop(SESSION_KEY, []) if hasattr(request, "session") else []
    for news in News.objects.filter(pk__in=closed):
        close(user, news)


class NewsListView(ListView):
    """Every published news, also the closed and the ended ones."""

    template_name = "catalog/news_list.html"
    context_object_name = "news_list"
    paginate_by = 10

    def get_queryset(self):
        return News.objects.published()  # "now" has to be the time of the request
