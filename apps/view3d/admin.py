import re

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from unfold.widgets import UnfoldAdminTextInputWidget

from apps.core.admin import ContentAdmin

from . import data
from .models import Description, Place


def parse_coordinates(text):
    """Swiss coordinates as map.geo.admin.ch shows them: 2’665’125, 1’167’473."""
    numbers = [int(n) for n in re.findall(r"\d{7}", re.sub(r"(?<=\d)[’'  ](?=\d)", "", text))]
    if len(numbers) != 2 or not (2_480_000 < numbers[0] < 2_840_000 and 1_070_000 < numbers[1] < 1_300_000):
        raise ValidationError("Zwei Zahlen mit je sieben Stellen, zum Beispiel 2’665’125, 1’167’473.")
    return numbers


class PlaceForm(forms.ModelForm):
    coordinates = forms.CharField(
        label="Koordinaten",
        widget=UnfoldAdminTextInputWidget(),
        help_text="Auf map.geo.admin.ch mit der rechten Maustaste auf den Ort klicken und «CH1903+ / LV95» kopieren.",
    )

    class Meta:
        model = Place
        fields = ["name", "text", "distance", "azimuth", "position"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["coordinates"].initial = f"{self.instance.east}, {self.instance.north}"

    def clean_coordinates(self):
        self.instance.east, self.instance.north = parse_coordinates(self.cleaned_data["coordinates"])
        return self.cleaned_data["coordinates"]


@admin.register(Place)
class PlaceAdmin(ContentAdmin):
    form = PlaceForm
    fields = ["name", "text", "coordinates", "distance", "azimuth", "position"]
    list_display = ["name", "text", "position"]
    search_fields = ["name", "text"]
    list_before_template = "admin/view3d/state.html"

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {"dataset": data.current(), **(extra_context or {})})


@admin.register(Description)
class DescriptionAdmin(ContentAdmin):
    def has_add_permission(self, request):
        return super().has_add_permission(request) and not Description.objects.exists()
