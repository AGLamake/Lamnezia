"""Registry of what uses the network lists: the split groups and the cascade rules.

An app that uses lists registers a consumer. The update downloads only the lists some consumer
needs, and tells every consumer of a changed list and of one it could not take.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import Any

from django.db.models import Q, QuerySet

from apps.netlists.models import NetworkList


@dataclass(frozen=True)
class StaleList:
    """A list the last update did not take: the days since the last good one, and why."""

    network_list: NetworkList
    days: int
    error: str
    today: date


class ListConsumer(ABC):
    @abstractmethod
    def needed(self) -> QuerySet[Any, int]:
        """The primary keys of the lists to keep fresh."""

    @abstractmethod
    def changed(self, network_list: NetworkList) -> None:
        """The networks of the list are other now; runs in the transaction that saved them."""

    @abstractmethod
    def stale(self, stale: StaleList) -> None:
        """The list was not taken; called at every failed update, hourly while it fails."""


_consumers: dict[str, ListConsumer] = {}


def register(name: str, consumer: ListConsumer) -> None:
    _consumers[name] = consumer


def needed_lists() -> QuerySet[NetworkList]:
    needed = Q(pk__in=())
    for consumer in _consumers.values():
        needed |= Q(pk__in=consumer.needed())
    return NetworkList.objects.filter(needed)


def tell_changed(network_list: NetworkList) -> None:
    for consumer in _consumers.values():
        consumer.changed(network_list)


def tell_stale(stale: StaleList) -> None:
    for consumer in _consumers.values():
        consumer.stale(stale)
