"""Tells the users of a network list that it was saved with other networks, as own ones are."""

from collections.abc import Iterable
from typing import Any

from django.db.models.signals import post_save

from apps.netlists.models import NetworkList
from apps.netlists.services.consumers import tell_changed


def on_list_saved(
    sender: type[NetworkList],
    instance: NetworkList,
    created: bool,
    update_fields: Iterable[str] | None = None,
    **kwargs: Any,
) -> None:
    if not created and (update_fields is None or "networks" in update_fields):
        tell_changed(instance)


def connect() -> None:
    post_save.connect(on_list_saved, sender=NetworkList, dispatch_uid="netlists.saved")
