"""Operation kinds of the cascade; registered in `CascadeConfig.ready()`."""

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.cascade.models import CascadeAgent
from apps.cascade.services.deployment import (
    INSTALL_KIND,
    REMOVE_KIND,
    UPDATE_KIND,
    CascadeDeployment,
)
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


def _deployment(ctx: OperationContext) -> CascadeDeployment | None:
    """None when the cascade was removed before the operation started."""
    with ctx.step(_("Find the cascade")):
        agents = CascadeAgent.objects.select_related("server")
        agent = agents.filter(server_id=ctx.params["server_id"]).first()
        if agent is None:
            ctx.log(_("The cascade is no longer on the server: nothing to do."))
            return None
    return CascadeDeployment(agent, ctx)
