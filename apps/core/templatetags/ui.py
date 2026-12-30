from django import template
from django.utils.html import format_html

register = template.Library()


@register.filter
def initials(value):
    words = str(value or '').split()
    return ''.join(word[0] for word in words[:2]).upper() or 'SD'


@register.filter
def mul(value, number):
    try:
        return float(value) * float(number)
    except (TypeError, ValueError):
        return ''


@register.filter
def add(value, number):
    try:
        return float(value) + float(number)
    except (TypeError, ValueError):
        return ''


@register.filter
def div(value, number):
    try:
        return float(value) / float(number)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0


@register.filter
def get_item(value, key):
    try:
        return value.get(key, '') if hasattr(value, 'get') else value[int(key)]
    except (TypeError, ValueError, KeyError, IndexError):
        return ''


@register.filter
def percent(value):
    try:
        return f'{float(value):.1f}'
    except (TypeError, ValueError):
        return '0.0'


@register.inclusion_tag('core/icon.html')
def icon(name, class_name=''):
    return {'name': name, 'class_name': class_name}
