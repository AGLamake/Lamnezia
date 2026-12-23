"""Operation kinds of the cascade; registered in `CascadeConfig.ready()`."""

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.cascade.models import CascadeAgent, Exit, ExitKind
from apps.cascade.services.deployment import (
    INSTALL_KIND,
    REMOVE_KIND,
    UPDATE_KIND,
    CascadeDeployment,
)
from apps.cascade.services.exit_peers import ExitPeers
from apps.cascade.services.exits import PLACE_KIND, REMOVE_EXIT_KIND
from apps.cascade.services.warp import RENEW_WARP_KIND, WARP_KIND, WarpSetup, server_of
from apps.cascade.services.warp_rules import WarpMode
from apps.operations.services.context import OperationContext
from apps.operations.services.registry import operations


@operations.register(INSTALL_KIND, gettext_lazy("Install the cascade"))
def install_cascade(ctx: OperationContext) -> None:
    deployment = _deployment(ctx)
    if deployment is not None:
        deployment.install(ctx.params.get("confirmed", ()))


@operations.register(UPDATE_KIND, gettext_lazy("Update the cascade"))
def update_cascade(ctx: OperationContext) -> None:
    deployment = _deployment(ctx)
    if deployment is not None:
        deployment.update()


@operations.register(REMOVE_KIND, gettext_lazy("Remove the cascade"))
def remove_cascade(ctx: OperationContext) -> None:
    deployment = _deployment(ctx)
    if deployment is not None:
        deployment.remove()


@operations.register(PLACE_KIND, gettext_lazy("Add the service peer of a cascade exit"))
def place_exit(ctx: OperationContext) -> None:
    agent, way = _agent(ctx), _exit(ctx)
    if agent is not None and way is not None:
        ExitPeers(way, ctx).place(agent)


@operations.register(REMOVE_EXIT_KIND, gettext_lazy("Remove a cascade exit"))
def remove_exit(ctx: OperationContext) -> None:
    way = _exit(ctx)
    if way is None:
        return
    if way.kind == ExitKind.WARP:
        WarpSetup(server_of(way), ctx).remove(way)
    else:
        ExitPeers(way, ctx).remove(forget=ctx.params["forget"])


@operations.register(WARP_KIND, gettext_lazy("Set up Cloudflare WARP as a cascade exit"))
def set_up_warp(ctx: OperationContext) -> None:
    agent = _agent(ctx)
    if agent is not None:
        WarpSetup(agent.server, ctx).set_up(WarpMode(ctx.params["mode"]))


@operations.register(RENEW_WARP_KIND, gettext_lazy("Register in Cloudflare WARP again"))
def renew_warp(ctx: OperationContext) -> None:
    way = _exit(ctx)
    if way is not None:
        WarpSetup(server_of(way), ctx).renew(way)


def _exit(ctx: OperationContext) -> Exit | None:
    """None when the exit was removed before the operation started."""
    with ctx.step(_("Find the exit")):
        exits = Exit.objects.select_related("instance__server", "server")
        way = exits.filter(pk=ctx.params["exit_id"]).first()
        if way is None:
            ctx.log(_("The exit is no longer in the panel: nothing to do."))
        return way


def _deployment(ctx: OperationContext) -> CascadeDeployment | None:
    agent = _agent(ctx)
    return CascadeDeployment(agent, ctx) if agent is not None else None


def _agent(ctx: OperationContext) -> CascadeAgent | None:
    """None when the cascade was removed before the operation started."""
    with ctx.step(_("Find the cascade")):
        agents = CascadeAgent.objects.select_related("server")
        agent = agents.filter(server_id=ctx.params["server_id"]).first()
        if agent is None:
            ctx.log(_("The cascade is no longer on the server: nothing to do."))
        return agent
