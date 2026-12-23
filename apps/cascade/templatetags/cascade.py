"""Template tags of the cascade card: the exits with their buttons and the forms that add one."""

from dataclasses import dataclass
from typing import Any

from django import template

from apps.cascade.forms import ExitImportForm, ExitProxyForm
from apps.cascade.models import CascadeAgent, Exit, ExitPeer
from apps.cascade.services.exits import exit_candidates

register = template.Library()


@dataclass(frozen=True)
class ExitRow:
    """An exit as the card of one server shows it; `peer` is the service peer of that server."""

    exit: Exit
    peer: ExitPeer | None
    own: bool  # leads to the server of the card itself

    @property
    def placed(self) -> bool:
        return self.peer is not None and self.peer.address is not None

    @property
    def silent(self) -> bool:
        """The exit server does not answer, so only the panel can forget the exit."""
        return self.exit.instance is not None and self.exit.instance.server.online is False


@register.inclusion_tag("cascade/_exits.html", takes_context=True)
def cascade_exits(context: template.Context, agent: CascadeAgent) -> dict[str, Any]:
    """Every exit of the panel and the forms that add one."""
    peers = {peer.exit_id: peer for peer in agent.exit_peers.select_related("exit__instance")}
    exits = Exit.objects.select_related("instance__server")
    return {
        "csrf_token": context.get("csrf_token"),
        "server": agent.server,
        "rows": [ExitRow(way, peers.get(way.pk), _leads_to(way, agent.server_id)) for way in exits],
        "candidates": exit_candidates(agent.server),
        "form": ExitImportForm(auto_id="exit_%s"),
        "proxy_form": ExitProxyForm(auto_id="proxy_%s"),
    }


def _leads_to(way: Exit, server_id: int) -> bool:
    return way.instance is not None and way.instance.server_id == server_id
