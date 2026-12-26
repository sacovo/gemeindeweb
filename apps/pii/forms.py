"""The question inside a model form, and inside a dialog."""

from unfold.forms import BaseDialogForm

from .review import LOOK, SEEN, review_change


class PersonalDataCheckForm:
    """Mixed into the forms of PersonalDataCheckMixin and of its inlines."""

    pii = None  # the question for the template
    pii_review = None  # None: there was nothing to check
    pii_field, pii_no = "personal_data", "no"

    def _post_clean(self):
        super()._post_clean()
        if self.errors or self.pii_field not in self.cleaned_data or self.cleaned_data.get("DELETE"):
            return
        self.pii_review = review_change(
            self.instance,
            seen=self.data.getlist(SEEN) if hasattr(self.data, "getlist") else (),
            field=self.pii_field,
            no=self.pii_no,
            changed=bool(set(self.changed_data) - {"delete_on"}),
        )
        if self.pii_review and self.pii_review.question:
            self.pii = {**self.pii_review.question, "prefix": self.prefix or ""}
            self.add_error(self.pii_field, LOOK)


def with_check(form, field="personal_data", no="no"):
    if issubclass(form, PersonalDataCheckForm) or field not in form.base_fields:
        return form
    return type(form.__name__, (PersonalDataCheckForm, form), {"pii_field": field, "pii_no": no})


class PublishDialogForm(BaseDialogForm):
    """A dialog that shows the question at once and stays open until it is answered."""

    def look(self):
        """Returns the reviews. Looked at once per request."""
        if not hasattr(self, "_reviews"):
            self._reviews = self.get_reviews(self.request.POST.getlist(SEEN))
        return self._reviews

    def get_reviews(self, seen):
        raise NotImplementedError

    def clean(self):
        data = super().clean()
        if any(review.question for review in self.look()):
            self.add_error(None, LOOK)
        return data
