import re
from functools import reduce
from operator import or_

from django.apps import apps
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector, TrigramWordSimilarity
from django.db.models import Case, F, FloatField, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.html import strip_tags

from .models import SearchEntry, Synonym

UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "é": "e", "è": "e", "à": "a"})
VECTOR = (
    SearchVector("title", weight="A", config="german")
    + SearchVector("keywords", weight="A", config="german")
    + SearchVector("summary", weight="B", config="german")
    + SearchVector("body", weight="C", config="german")
)


def fold(text):
    """Büro, buero and BÜRO are the same word."""
    return text.lower().translate(UMLAUTS)


def indexed_models():
    return [m for m in apps.get_models() if hasattr(m, "search_document")]


def index_object(model, pk):
    label = model._meta.label_lower
    obj = model._default_manager.filter(pk=pk).first()
    doc = obj.search_document() if obj else None
    if not doc:
        SearchEntry.objects.filter(model=label, object_id=pk).delete()
        return
    doc["body"] = re.sub(r"\s+", " ", strip_tags(doc.get("body", "").replace("<", " <"))).strip()
    doc["title"], doc["summary"] = doc["title"][:400], doc.get("summary", "")[:300]
    values = {
        "keywords": "",
        "date": None,
        "visible_until": None,
        "boost": 0,
        **doc,
        "url": obj.get_absolute_url(),
        "folded": fold(f"{doc['title']} {doc.get('keywords', '')}")[:800],
    }
    entry, _ = SearchEntry.objects.update_or_create(model=label, object_id=pk, defaults=values)
    SearchEntry.objects.filter(pk=entry.pk).update(vector=VECTOR)


def rebuild():
    labels = []
    for model in indexed_models():
        labels.append(model._meta.label_lower)
        pks = list(model._default_manager.values_list("pk", flat=True))
        SearchEntry.objects.filter(model=labels[-1]).exclude(object_id__in=pks).delete()
        for pk in pks:
            index_object(model, pk)
    SearchEntry.objects.exclude(model__in=labels).delete()


def _variants(text):
    """The query itself plus one variant per synonym."""
    words = re.findall(r"\w+", text.lower())[:8]
    variants = [words]
    known = {fold(s.term): s.meanings for s in Synonym.objects.all()} if words else {}
    for i, word in enumerate(words):
        for meaning in known.get(fold(word), "").split(","):
            meaning_words = re.findall(r"\w+", meaning.lower())
            if meaning_words:
                variants.append(words[:i] + meaning_words + words[i + 1 :])
    return [v for v in variants if v]


def search(text, limit=30):
    variants = _variants(text)
    if not variants:
        return []
    query = reduce(
        or_, (SearchQuery(" & ".join(f"{w}:*" for w in v), search_type="raw", config="german") for v in variants)
    )
    # Short words look alike too easily ("Hund" and "und"), so typos are only forgiven in longer ones.
    tolerance = 0.6 if len(max(variants[0], key=len)) > 5 else 0.85
    similarity = TrigramWordSimilarity(fold(" ".join(variants[0])), "folded")
    today = timezone.localdate()
    return list(
        SearchEntry.objects.filter(Q(visible_until=None) | Q(visible_until__gte=today))
        .annotate(
            similarity=similarity, rank=Coalesce(SearchRank(F("vector"), query), Value(0.0), output_field=FloatField())
        )
        .filter(Q(vector=query) | Q(similarity__gte=tolerance))
        # A word that only looks alike ("Schulden" and "Schule") benefits less from the kind of page.
        .annotate(weight=Case(When(vector=query, then=F("boost")), default=F("boost") * 0.6, output_field=FloatField()))
        .annotate(score=F("rank") + F("similarity") * 0.6 + F("weight"))
        .order_by("-score", F("date").desc(nulls_last=True))[:limit]
    )
