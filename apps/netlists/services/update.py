"""The daily update of the network lists.

The panel downloads every list in use once a day and keeps the last good one (docs/SPLIT.md
4.5). A list that did not download, did not read or has less than half of the networks before
is not taken: its users keep the networks they have, the list shows the error, and its users
tell the administrators. A failed list is tried again at the next hourly run. The servers never
download lists themselves.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from ipaddress import IPv4Network

from django.db import transaction
from django.db.models import Q, QuerySet

from amnezia_core.split_lists import SourceFormat, SplitListError
from apps.netlists.models import (
    LIST_ERROR_LENGTH,
    ListFailure,
    ListKind,
    NetworkList,
    networks_text,
)
from apps.netlists.services.consumers import StaleList, needed_lists, tell_changed, tell_stale
from apps.notifications.services.addresses import AddressGuard
from apps.notifications.services.channels import DeliveryError, HttpClient

# The RIPE NCC delegations take about 8 MB.
DOWNLOAD_LIMIT = 64 * 1024 * 1024
DOWNLOAD_TIMEOUT = 120
UPDATE_INTERVAL = timedelta(days=1)
_DAY = timedelta(days=1).total_seconds()


def update_soon() -> None:
    """Update the lists that are due, a new one among them, once the transaction commits."""
    from apps.netlists.tasks import update  # noqa: PLC0415  the tasks import services

    transaction.on_commit(update.delay)


@dataclass(frozen=True)
class _Failure:
    """Why a list was not taken, and the technical details for the administrator."""

    reason: ListFailure
    detail: str


class ListUpdate:
    """One run of the update over the lists that are due."""

    def __init__(self, http: HttpClient, now: datetime) -> None:
        self._http = http
        self._now = now

    @classmethod
    def from_settings(cls, now: datetime) -> "ListUpdate":
        return cls(HttpClient(DOWNLOAD_TIMEOUT, AddressGuard.from_settings()), now)

    def due(self) -> QuerySet[NetworkList]:
        """Lists in use never checked, checked a day ago or more, or failed last time."""
        stale = Q(checked_at__isnull=True) | Q(checked_at__lte=self._now - UPDATE_INTERVAL)
        return needed_lists().filter(stale | ~Q(error="")).exclude(kind=ListKind.OWN)

    def run(self, lists: Iterable[NetworkList]) -> None:
        for network_list in lists:
            self._take(network_list, self._read(network_list))

    def _read(self, network_list: NetworkList) -> tuple[IPv4Network, ...] | _Failure:
        """The networks at the address, or why they are not taken."""
        try:
            body = self._http.get(network_list.source_url, limit=DOWNLOAD_LIMIT)
        except DeliveryError as error:
            return _Failure(ListFailure.DOWNLOAD, str(error))
        try:
            networks = SourceFormat(network_list.format).parse(
                body.decode("utf-8", errors="replace")
            )
        except SplitListError as error:
            return _Failure(ListFailure.FORMAT, str(error))
        if len(networks) * 2 < network_list.size:
            return _Failure(ListFailure.SHRUNK, f"{len(networks)} / {network_list.size}")
        return networks

    def _take(self, network_list: NetworkList, result: tuple[IPv4Network, ...] | _Failure) -> None:
        # The list may be deleted during the download: an update brings none back.
        found = NetworkList.objects.filter(pk=network_list.pk)
        if isinstance(result, _Failure):
            error = result.detail[:LIST_ERROR_LENGTH]
            found.update(checked_at=self._now, failure=result.reason, error=error)
            self._report(network_list, f"{result.reason.label} {result.detail}")
            return
        text = networks_text(result)
        with transaction.atomic():
            found.update(
                networks=text,
                size=len(result),
                updated_at=self._now,
                checked_at=self._now,
                failure="",
                error="",
            )
            if text != network_list.networks:
                tell_changed(network_list)

    def _report(self, network_list: NetworkList, error: str) -> None:
        """The days count from the last good list."""
        since = network_list.updated_at or network_list.created_at
        days = max(1, math.ceil((self._now - since).total_seconds() / _DAY))
        tell_stale(StaleList(network_list, days, error, self._now.date()))
