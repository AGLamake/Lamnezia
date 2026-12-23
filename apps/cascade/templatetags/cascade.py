"""Template tags of the cascade card: the rules, the exits with their buttons and the forms that
add one."""

from dataclasses import dataclass
from typing import Any

from django import template

from apps.cascade.forms import ExitImportForm, ExitProxyForm
from apps.cascade.models import CascadeAgent, Exit, ExitKind, ExitPeer
from apps.cascade.services.exits import exit_candidates
from apps.cascade.services.rule_lines import server_lines
from apps.cascade.services.warp_rules import WarpMode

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
    """The exits the server may use and the forms that add one."""
    peers = {peer.exit_id: peer for peer in agent.exit_peers.select_related("exit__instance")}
    exits = Exit.objects.offered_to(agent.server_id).select_related("instance__server")
    warp = any(way.kind == ExitKind.WARP for way in exits)
    return {
        "csrf_token": context.get("csrf_token"),
        "server": agent.server,
        "warp": warp,
        "warp_modes": [mode for mode in WarpMode if not (warp and mode == WarpMode.ADD)],
        "rows": [ExitRow(way, peers.get(way.pk), _leads_to(way, agent.server_id)) for way in exits],
        "candidates": exit_candidates(agent.server),
        "form": ExitImportForm(auto_id="exit_%s"),
        "proxy_form": ExitProxyForm(auto_id="proxy_%s"),
    }


@register.inclusion_tag("cascade/_rules.html", takes_context=True)
def cascade_rules(context: template.Context, agent: CascadeAgent) -> dict[str, Any]:
    """The rules of the server in order, with their buttons."""
    return {
        "csrf_token": context.get("csrf_token"),
        "server": agent.server,
        "lines": server_lines(agent.server_id),
    }


def _leads_to(way: Exit, server_id: int) -> bool:
    return way.instance is not None and way.instance.server_id == server_id
