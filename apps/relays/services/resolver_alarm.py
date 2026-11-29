"""The staff alarm about a relay resolver that stays failed or missing in the image.

A resolver may fail for a moment while unbound starts again, so the alarm waits `DELAY` of
readings that all tell it is not working. It is told once per failure and its pair once the
resolver works again or the relay keeps no split group (notifications/services/trouble.py).
"""

from datetime import datetime, timedelta

from django.utils.translation import gettext_noop

from amnezia_core.relay import ResolverState, ResolverStatus
from apps.notifications.events import Event
from apps.notifications.services.trouble import open_troubles, report_recovery, report_trouble
from apps.relays.models import Relay

DELAY = timedelta(minutes=10)

_FAILING = frozenset({ResolverStatus.FAILED, ResolverStatus.MISSING})
# The reason of a missing resolver, which the agent tells by the status alone.
_NOT_IN_IMAGE = gettext_noop("unbound is not in the relay image")


class ResolverAlarm:
    """Follows the resolver of one relay over its readings; the caller saves `FIELDS`."""

    FIELDS = ("resolver_failing_since",)

    def __init__(self, relay: Relay, now: datetime) -> None:
        self._relay = relay
        self._now = now

    def follow(self, resolver: ResolverState) -> None:
        relay = self._relay
        if resolver.status not in _FAILING:
            relay.resolver_failing_since = None
            self._recover()
            return
        if relay.resolver_failing_since is None:
            relay.resolver_failing_since = self._now
        if self._now - relay.resolver_failing_since >= DELAY:
            self._report(resolver)

    def _prefix(self) -> str:
        return f"{Event.RELAY_RESOLVER_FAILED}:{self._relay.server_id}:"

    def _data(self) -> dict[str, str]:
        server = self._relay.server
        since = self._relay.resolver_failing_since
        return {
            "relay": server.name,
            "host": server.host,
            "since": since.isoformat() if since else "",
        }

    def _report(self, resolver: ResolverState) -> None:
        error = resolver.error if resolver.status == ResolverStatus.FAILED else _NOT_IN_IMAGE
        data = {**self._data(), "error": error or "-"}
        report_trouble(Event.RELAY_RESOLVER_FAILED, data, key=f"{self._prefix()}{data['since']}")

    def _recover(self) -> None:
        prefix = self._prefix()
        for key in open_troubles(prefix):
            since = key.removeprefix(prefix)
            data = {**self._data(), "since": since}
            report_recovery(
                key,
                Event.RELAY_RESOLVER_WORKS,
                data,
                key=f"{Event.RELAY_RESOLVER_WORKS}:{self._relay.server_id}:{since}",
            )
