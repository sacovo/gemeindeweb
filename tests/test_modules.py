import pytest
from django.http import Http404, HttpResponse
from django.test import RequestFactory
from django.urls import reverse

from apps.core.models import SiteConfig
from apps.core.modules import is_enabled, module_required

pytestmark = pytest.mark.django_db


def test_a_module_that_is_off_does_not_exist():
    view = module_required("votes")(lambda request: HttpResponse("ok"))
    request = RequestFactory().get("/")
    SiteConfig.objects.create(name="Testwil")
    with pytest.raises(Http404):
        view(request)
    SiteConfig.objects.update(modules=["votes"])
    assert view(request).status_code == 200 and not is_enabled("view3d")


def test_modules_need_the_official_number(admin_client, commune):
    url = reverse("admin:core_siteconfig_change", args=[1])
    page = admin_client.get(url)
    data = {k: v for k, v in page.context["adminform"].form.initial.items() if v is not None}
    data |= {"hours-TOTAL_FORMS": 0, "hours-INITIAL_FORMS": 0, "modules": ["votes"]}
    assert "brauchen die BFS-Nummer" in admin_client.post(url, data).content.decode()
    assert admin_client.post(url, {**data, "bfs_number": 4082}).status_code == 302
    assert SiteConfig.load().modules == ["votes"]
    assert "modules" in admin_client.post(url, {**data, "modules": ["unsinn"]}).context["adminform"].form.errors
