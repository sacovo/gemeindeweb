"""Departments in the search of AI assistants."""

from .models import Department


def _department_hit(pk):
    department = Department.objects.filter(pk=pk).first()
    return department and {"title": department.name, "url": department.get_absolute_url()}


SEARCH_HITS = {"directory.department": _department_hit}
