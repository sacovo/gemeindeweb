from datetime import timedelta

import pytest
from django.contrib.admin.models import LogEntry
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.core.models import Erasure
from apps.core.tasks import erase_personal_data
from apps.news.models import Article, Event
from apps.politics.models import Business, BusinessDocument, Session
from apps.search.engine import index_object, search
from apps.search.models import SearchEntry

pytestmark = pytest.mark.django_db


def day(offset):
    return timezone.localdate() + timedelta(days=offset)


def test_the_question_must_be_answered_and_yes_needs_a_future_date():
    article = Article(title="Neue Leiterin")
    for answer, date in (("", None), ("yes", None), ("yes", day(0)), ("yes", day(-1))):
        article.personal_data, article.delete_on = answer, date
        with pytest.raises(ValidationError):
            article.full_clean()
    article.delete_on = day(1)
    article.full_clean()
    article.personal_data = "no"
    article.full_clean()
    assert article.delete_on is None
    with pytest.raises(IntegrityError), transaction.atomic():
        Article.objects.create(title="x", personal_data="yes")


def test_admin_asks_and_has_no_preselected_answer(admin_client):
    url = reverse("admin:news_article_add")
    form = admin_client.get(url).context["adminform"].form
    assert not form["personal_data"].value()
    data = {"title": "Jubiläum", "published_on": day(0).isoformat(), "body": ""}
    assert "Bitte beantworten Sie diese Frage" in admin_client.post(url, data).content.decode()
    assert "Wann sollen" in admin_client.post(url, {**data, "personal_data": "yes"}).content.decode()
    assert admin_client.post(url, {**data, "personal_data": "yes", "delete_on": day(9).isoformat()}).status_code == 302


def test_gone_on_the_day_even_without_worker(client):
    session = Session.objects.create(title="Sitzung", starts_at=timezone.now())
    article = Article.objects.create(title="Frau Ruchti", personal_data="yes", delete_on=day(1))
    event = Event.objects.create(title="Fest Ruchti", starts_on=day(3), personal_data="yes", delete_on=day(1))
    business = Business.objects.create(
        number="9", title="Gesuch Ruchti", kind="Antrag", date=day(0), personal_data="yes", delete_on=day(1)
    )
    session.business.add(business)
    pages = [o.get_absolute_url() for o in (article, event, business)]
    lists = ["/", "/aktuelles/", "/veranstaltungen/", "/leben/", "/politik/", "/politik/geschaefte/"]
    lists.append(session.get_absolute_url())
    for obj in (article, event, business):
        index_object(type(obj), obj.pk)
    assert [client.get(p).status_code for p in pages] == [200] * 3 and search("Ruchti")
    for model in (Article, Event, Business):
        model.objects.update(delete_on=day(0))
    SearchEntry.objects.update(visible_until=day(-1))
    assert [client.get(p).status_code for p in pages] == [404] * 3 and not search("Ruchti")
    for path in lists:
        assert "Ruchti" not in client.get(path).content.decode(), path


def test_index_never_outlives_the_date():
    article = Article.objects.create(title="Frau Ruchti", personal_data="yes", delete_on=day(5))
    index_object(Article, article.pk)
    assert SearchEntry.objects.get().visible_until == day(4)


def test_single_document_disappears_and_the_business_stays(client):
    business = Business.objects.create(number="7", title="Einteilung", kind="Antrag", date=day(0), personal_data="no")
    document = BusinessDocument.objects.create(
        business=business, title="Namensliste", url="https://example.org/a", personal_data="yes", delete_on=day(0)
    )
    assert "Namensliste" not in client.get(business.get_absolute_url()).content.decode()
    assert erase_personal_data() == 1
    assert not BusinessDocument.objects.filter(pk=document.pk).exists() and Business.objects.exists()


def test_erasing_leaves_no_names_behind(admin_client):
    data = {"title": "Rosa Ruchti", "published_on": day(0).isoformat(), "body": "", "personal_data": "yes"}
    admin_client.post(reverse("admin:news_article_add"), {**data, "delete_on": day(3).isoformat()})
    article = Article.objects.get()
    index_object(Article, article.pk)
    assert LogEntry.objects.filter(object_repr__contains="Rosa").exists()
    assert erase_personal_data() == 0
    Article.objects.update(delete_on=day(0))
    assert erase_personal_data() == 1 and erase_personal_data() == 0
    assert not Article.objects.exists() and not SearchEntry.objects.exists()
    assert not LogEntry.objects.filter(object_repr__contains="Rosa").exists()
    assert not LogEntry.objects.filter(change_message__contains="Rosa").exists()
    assert "Ruchti" not in str(Erasure.objects.values())


def test_one_failure_does_not_stop_the_rest(monkeypatch):
    Article.objects.create(title="a", personal_data="yes", delete_on=day(0))
    Event.objects.create(title="b", starts_on=day(0), personal_data="yes", delete_on=day(0))

    def broken(self):
        raise RuntimeError

    monkeypatch.setattr(Article, "erase", broken)
    assert erase_personal_data() == 1
    assert Article.objects.exists() and not Event.objects.exists()
    assert Erasure.objects.count() == 1


def test_overview_lists_open_questions_and_due_dates(admin_client):
    Article.objects.create(title="Alt")
    Event.objects.create(title="Fest Ruchti", starts_on=day(3), personal_data="yes", delete_on=day(5))
    page = admin_client.get("/admin/").content.decode()
    assert "Frage nach Personendaten offen" in page and "Fest Ruchti" in page
    assert "Alt" in admin_client.get("/admin/news/article/?personendaten=offen").content.decode()
