"""Template tags of the cascade card: the rules, the exits with their buttons and the forms that
add one."""

from dataclasses import dataclass
from typing import Any

from django import template

from apps.cascade.forms import ExitImportForm, ExitProxyForm
from apps.cascade.models import CascadeAgent, Exit, ExitKind, ExitPeer
from apps.cascade.ru_forms import RuAddressesForm
from apps.cascade.services.exits import exit_candidates
from apps.cascade.services.group_rules import group_of, other_members, rules_differ
from apps.cascade.services.groups import split_group
from apps.cascade.services.ru_addresses import RuMode, mode_of, ru_rules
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
    """The rules of the server in order, with their buttons, and what its group means for them."""
    lines = server_lines(agent.server_id)
    group = group_of(agent.server_id)
    others = other_members(group, agent.server_id) if group else []
    return {
        "csrf_token": context.get("csrf_token"),
        "server": agent.server,
        "lines": lines,
        "group": group,
        "others": others,
        "differs": rules_differ(agent.server_id, others),
        "idle": split_group(agent.server_id) is not None
        and any(line.rule.selected for line in lines),
    }


@register.inclusion_tag("cascade/_ru_addresses.html", takes_context=True)
def cascade_ru_addresses(context: template.Context, agent: CascadeAgent) -> dict[str, Any]:
    """The choice for Russian addresses, and whether it really decides for them."""
    rules = ru_rules(agent.server_id)
    rule = rules[0] if rules else None
    mode = mode_of(rule)
    step = rule.steps.first() if rule else None
    warp = Exit.objects.filter(server=agent.server_id).first()
    chosen = step.exit_id if step else warp.pk if warp else None
    lines = server_lines(agent.server_id)
    return {
        "csrf_token": context.get("csrf_token"),
        "server": agent.server,
        "form": RuAddressesForm(
            server=agent.server, initial={"mode": mode, "way": chosen}, auto_id="ru_%s"
        ),
        "dropped": mode == RuMode.DROP,
        "number": next((line.number for line in lines if line.rule == rule), 0),
        "network_list": rule.lists.defer("networks").first() if rule else None,
    }


def _leads_to(way: Exit, server_id: int) -> bool:
    return way.instance is not None and way.instance.server_id == server_id
