"""The cascade rules as users of the network lists: a changed list goes to the agents at once."""

from typing import Any

from django.db.models import QuerySet

from apps.cascade.models import RuleList
from apps.cascade.receivers import request_sync
from apps.netlists.models import NetworkList
from apps.netlists.services.consumers import ListConsumer, StaleList, register
from apps.notifications.events import Event
from apps.notifications.services.delivery import emit
from apps.servers.models import Server


class CascadeRules(ListConsumer):
    def needed(self) -> QuerySet[Any, int]:
        return RuleList.objects.values_list("network_list", flat=True)

    def changed(self, network_list: NetworkList) -> None:
        request_sync(network_list.rules.values_list("server_id", flat=True))

    def stale(self, stale: StaleList) -> None:
        """Once a day for each server, however many of its rules use the list."""
        network_list = stale.network_list
        servers = Server.objects.filter(cascade_rules__lists=network_list).distinct()
        for server in servers:
            data = {
                "server": server.name,
                "host": server.host,
                "source": network_list.origin,
                "days": stale.days,
                "error": stale.error,
            }
            key = f"cascade_list_stale:{server.pk}:{network_list.pk}:{stale.today}"
            emit(Event.CASCADE_LIST_STALE, data, key=key)


register("cascade", CascadeRules())
