"""Other modules can follow a calendar. They register here, so that this app knows nothing about them.

A follower is called inside a transaction, right after the dates changed, and adapts its own data. It returns what that
meant as a list of Effect. The clerk sees the list first: until it is confirmed, everything is rolled back.
"""

from dataclasses import dataclass, field

_followers = []


@dataclass(frozen=True)
class Effect:
    title: str
    lines: list = field(default_factory=list)
    url: str = ""
    is_conflict: bool = False


def follow(function):
    """function(calendar, inform) -> [Effect]"""
    if function not in _followers:
        _followers.append(function)
    return function


def changed(calendar, inform):
    return [effect for function in _followers for effect in function(calendar, inform)]
