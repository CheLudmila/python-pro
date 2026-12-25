from django import template

register = template.Library()


@register.filter
def page_numbers(page):
    """Page numbers around the current one; ``None`` stands for a gap: 1 … 4 5 6 … 12."""
    paginator = page.paginator
    numbers = paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
    return [None if number == paginator.ELLIPSIS else number for number in numbers]
