"""Model attributes that are encrypted when the row is saved, with the same keys as form entries."""

from django.db import models

from apps.forms import crypto


class Secret:
    """Reads and writes any JSON value. The column next to it only holds the encrypted form.

    Reading raises crypto.Unreadable when no key fits. A value nobody touched is never written back.
    """

    def __init__(self, column, empty=str):
        self.column, self.empty = column, empty

    def __set_name__(self, owner, name):
        self.slot = f"_secret_{name}"

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        if self.slot not in obj.__dict__:
            token = getattr(obj, self.column)
            obj.__dict__[self.slot] = crypto.decrypt_json(token) if token else self.empty()
        return obj.__dict__[self.slot]

    def __set__(self, obj, value):
        obj.__dict__[self.slot] = value

    def seal(self, obj):
        if self.slot in obj.__dict__:
            setattr(obj, self.column, crypto.encrypt_json(obj.__dict__[self.slot]))


class SecretModel(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        for cls in type(self).__mro__:
            for attribute in vars(cls).values():
                if isinstance(attribute, Secret):
                    attribute.seal(self)
        super().save(*args, **kwargs)
