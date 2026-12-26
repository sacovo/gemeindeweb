from .models import Description, Place


def load_places(source):
    """Places and words for the 3D view. Without them the prepared data brings its own."""
    data = source.read("view3d", {})
    if not data:
        return
    Place.objects.all().delete()
    for i, row in enumerate(data.get("places", [])):
        Place.objects.create(position=i, **row)
    if data.get("description"):
        Description(text=data["description"]).save()
