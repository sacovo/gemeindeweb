from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="issues"),
    path("pruefen/", views.check, name="issue_check"),
    path("<int:year>/<int:number>/", views.detail, name="issue"),
    path("<int:year>/<int:number>/<int:position>.pdf", views.document, name="issue_document"),
]
