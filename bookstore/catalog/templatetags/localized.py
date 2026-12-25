from django import template

from catalog.localized import local

register = template.Library()
register.filter("local", local)
