"""Template tags of the protocols: the exit address card of a server."""

from typing import Any

from django import template

from apps.protocols.models import ExitAddress
from apps.protocols.services import exit_address
from apps.servers.models import Server

register = template.Library()


@register.inclusion_tag("protocols/_exit_address.html", takes_context=True)
def exit_address_card(context: dict[str, Any], server: Server) -> dict[str, Any]:
    """The exit address of a server with an Amnezia container or an exit address set."""
    return {
        "server": server,
        "shown": exit_address.shown(server),
        "record": ExitAddress.objects.filter(server=server).first(),
        "csrf_token": context.get("csrf_token"),
    }
