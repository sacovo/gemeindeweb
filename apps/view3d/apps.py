from django.apps import AppConfig


class View3dConfig(AppConfig):
    name = "apps.view3d"
    verbose_name = "3D-Ansicht"
    content_models = ["Place", "Description"]
    content_loader = "apps.view3d.loading.load_places"
    role_permissions = {
        "redaktion": [
            "view3d.view_place",
            "view3d.add_place",
            "view3d.change_place",
            "view3d.delete_place",
            "view3d.view_description",
            "view3d.change_description",
        ],
    }
