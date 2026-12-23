"""Shared lists at an address: taking one for a new use, and dropping it after the last."""

from django.db import transaction
from django.db.models import ProtectedError

from apps.netlists.models import ListFormat, ListKind, NetworkList


def list_at(url: str, list_format: ListFormat) -> NetworkList:
    """The list at this address, one for everything that uses it. Call it in the transaction
    that saves the use: the lock keeps `discard_unused` from deleting the list meanwhile."""
    found, _created = NetworkList.objects.select_for_update().get_or_create(
        kind=ListKind.URL, url=url, format=list_format
    )
    return found


def discard_unused(pk: int) -> None:
    """Delete a list at an address nothing uses any more. The next one with this address starts
    anew, so a list that really shrank is taken after deleting and adding it again."""
    with transaction.atomic():
        found = NetworkList.objects.select_for_update().filter(pk=pk, kind=ListKind.URL).first()
        if found is None:
            return
        try:
            found.delete()
        except ProtectedError:
            return  # a use protects its list
