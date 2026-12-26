from django import template
from django.utils import timezone

register = template.Library()


@register.simple_tag
def field_input(field):
    """The input with its help and errors named for screen readers. Its id is where the list of errors leads."""
    name, attrs = field.name, {"id": f"f-{field.name}"}
    described = [f"f-{name}-hilfe" if field.help_text else "", f"f-{name}-fehler" if field.errors else ""]
    if any(described):
        attrs["aria-describedby"] = " ".join(filter(None, described))
    if field.errors:
        attrs["aria-invalid"] = "true"
    if field.field.required:
        attrs["aria-required"] = "true"
    field.field.widget.is_required = False  # The browser's own bubbles are not in plain words
    return field.as_widget(attrs=attrs)


@register.filter
def group_help(option):
    """Who belongs to a group, next to its name."""
    instance = getattr(option.data["value"], "instance", None)
    return getattr(instance, "help_text", "")


@register.filter
def clock(value):
    return f"{timezone.localtime(value):%H.%M}"


@register.filter
def clock_value(value):
    """For a link that fills in the form."""
    return f"{timezone.localtime(value):%H:%M}"


@register.filter
def franken(amount):
    return f"{amount:.0f}" if amount == int(amount) else f"{amount:.2f}"


@register.filter
def staff_label(obj):
    """Who it is. Only for pages of the administration."""
    from apps.rooms.desk import label_of

    return label_of(obj)


@register.filter
def priority_for(clash, group):
    return clash.priority(group)
