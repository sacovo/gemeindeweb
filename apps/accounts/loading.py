from .roles import sync_roles


def load_roles(source):
    if source.read("accounts"):
        sync_roles()
