from .models import Synonym


def load_synonyms(source):
    for term, meanings in source.read("synonyms"):
        Synonym.objects.update_or_create(term=term, defaults={"meanings": meanings})
