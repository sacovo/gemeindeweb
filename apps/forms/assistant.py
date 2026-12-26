"""Online forms in the search of AI assistants. What people sent in is never read here."""

from .models import FormDefinition


def _form_hit(pk):
    form = FormDefinition.objects.not_expired().filter(pk=pk, is_published=True, personal_data="no").first()
    return form and {"title": form.title, "url": form.get_absolute_url()}


SEARCH_HITS = {"forms.formdefinition": _form_hit}
