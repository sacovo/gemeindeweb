from django.db import models
from django.urls import reverse

from apps.core.models import HtmlField


class Department(models.Model):
    name = models.CharField("Name", max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    description = HtmlField("Beschreibung", blank=True)
    phone = models.CharField("Telefon", max_length=30, blank=True)
    email = models.EmailField("E-Mail", blank=True)
    address = models.CharField("Adresse", max_length=200, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Abteilung"
        verbose_name_plural = "Abteilungen"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("department", args=[self.slug])

    @property
    def phone_href(self):
        return "tel:" + "".join(c for c in self.phone if c.isdigit() or c == "+")

    def search_document(self):
        return {
            "kind": "Verwaltung",
            "title": self.name,
            "summary": self.phone,
            "body": self.description,
            "boost": 0.15,
        }
