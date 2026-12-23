"""Buttons of the cascade card on the server page: install, update and remove the agent; add,
import and remove the exits."""

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.views import View

from apps.accounts.permissions import SectionRequiredMixin
from apps.accounts.services.access import Section
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.forms import ExitForm, ExitImportForm, ExitProxyForm
from apps.cascade.models import CascadeAgent, Exit
from apps.cascade.ru_forms import RuAddressesForm
from apps.cascade.services.deployment import INSTALL_KIND, REMOVE_KIND, UPDATE_KIND, start
from apps.cascade.services.exits import create_managed, remove_exit, save_exit, start_place
from apps.cascade.services.group_rules import copy_rules
from apps.cascade.services.ru_addresses import RuMode, set_ru_mode
from apps.cascade.services.warp import start_renewal, start_setup
from apps.cascade.services.warp_rules import WarpMode
from apps.operations.models import Operation
from apps.servers.models import Server


class CascadeCardView(SectionRequiredMixin, View):
    """A button of the card: opens the operation it starts, or goes back to the server page."""

    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, pk: int, **kwargs: int) -> HttpResponse:
        server = get_object_or_404(self.zone.servers(), pk=pk)
        try:
            operation = self.act(server, **kwargs)
        except CascadeError as error:
            messages.error(request, f"{error.message} {error.hint}")
            operation = None
        if operation is None:
            return redirect("servers:detail", pk=server.pk)
        return redirect("operations:detail", pk=operation.pk)

    def act(self, server: Server, **kwargs: int) -> Operation | None:
        raise NotImplementedError


class CascadeActionView(CascadeCardView):
    kind = ""

    def act(self, server: Server, **kwargs: int) -> Operation:
        """`confirmed` names the other containers the card listed when its button was pressed."""
        confirmed = self.request.POST.getlist("confirmed")
        return start(self.kind, server, user=self.member, ip=self.client_ip, confirmed=confirmed)


class CascadeInstallView(CascadeActionView):
    kind = INSTALL_KIND


class CascadeUpdateView(CascadeActionView):
    kind = UPDATE_KIND


class CascadeRemoveView(CascadeActionView):
    kind = REMOVE_KIND


class RulesCopyView(CascadeCardView):
    """Give the rules of the server to the other servers of its group."""

    def act(self, server: Server, **kwargs: int) -> None:
        copied = copy_rules(server, user=self.member, ip=self.client_ip)
        if copied.servers:
            names = ", ".join(target.name for target in copied.servers)
            text = _("The rules are copied to: %(servers)s.")
            messages.success(self.request, text % {"servers": names})
        for target, reason in copied.skipped:
            text = _("The server %(server)s keeps its rules: %(reason)s.")
            messages.warning(self.request, text % {"server": target.name, "reason": reason})


class ExitCreateView(CascadeCardView):
    """Make a protocol of another panel server an exit."""

    def act(self, server: Server, **kwargs: int) -> Operation:
        chosen = self.request.POST.get("instance", "")
        if not (chosen.isascii() and chosen.isdigit()):
            raise CascadeError(CascadeErrorCode.EXIT_TAKEN)
        agent = _agent_of(server)
        return create_managed(agent, int(chosen), user=self.member, ip=self.client_ip)


class ExitFormView(CascadeCardView):
    form_class: type[ExitForm]

    def act(self, server: Server, **kwargs: int) -> None:
        form = self.form_class(self.request.POST, self.request.FILES)
        if not form.is_valid():
            for errors in form.errors.values():
                messages.error(self.request, " ".join(str(error) for error in errors))
            return
        name = form.cleaned_data["name"]
        way = save_exit(name, form.way, user=self.member, ip=self.client_ip)
        messages.success(self.request, _("The exit “%(name)s” is added.") % {"name": way.name})


class ExitImportView(ExitFormView):
    form_class = ExitImportForm


class ExitProxyView(ExitFormView):
    form_class = ExitProxyForm


class ExitPlaceView(CascadeCardView):
    """Put the service peer of the server on the exit server again."""

    def act(self, server: Server, **kwargs: int) -> Operation:
        way = get_object_or_404(Exit, pk=kwargs["exit_id"], instance__isnull=False)
        return start_place(_agent_of(server), way, user=self.member, ip=self.client_ip)


class ExitRemoveView(CascadeCardView):
    """`forget` leaves the service peers on an exit server that does not answer."""

    def act(self, server: Server, **kwargs: int) -> Operation | None:
        way = get_object_or_404(Exit, pk=kwargs["exit_id"])
        forget = "forget" in self.request.POST
        operation = remove_exit(server, way, user=self.member, ip=self.client_ip, forget=forget)
        if operation is None:
            messages.success(
                self.request, _("The exit “%(name)s” is removed.") % {"name": way.name}
            )
        return operation


class WarpView(CascadeCardView):
    """Set up WARP on the server, or choose another traffic for it."""

    def act(self, server: Server, **kwargs: int) -> Operation:
        chosen = self.request.POST.get("mode", "")
        if chosen not in WarpMode:
            raise Http404
        agent = _agent_of(server)
        return start_setup(agent, WarpMode(chosen), user=self.member, ip=self.client_ip)


class WarpRenewView(CascadeCardView):
    def act(self, server: Server, **kwargs: int) -> Operation:
        way = get_object_or_404(Exit, server=server)
        return start_renewal(way, user=self.member, ip=self.client_ip)


class RuAddressesView(CascadeCardView):
    """Choose what happens to the Russian addresses the clients of the server ask for."""

    def act(self, server: Server, **kwargs: int) -> None:
        _agent_of(server)
        form = RuAddressesForm(self.request.POST, server=server)
        if not form.is_valid():
            for errors in form.errors.values():
                messages.error(self.request, " ".join(str(error) for error in errors))
            return
        mode, way = RuMode(form.cleaned_data["mode"]), form.cleaned_data["way"]
        set_ru_mode(server, mode, way, user=self.member, ip=self.client_ip)
        messages.success(self.request, _("Saved. The change goes to the server by itself."))


def _agent_of(server: Server) -> CascadeAgent:
    agent = CascadeAgent.objects.filter(server=server, installed_at__isnull=False).first()
    if agent is None:
        raise CascadeError(CascadeErrorCode.NOT_INSTALLED, str(server))
    return agent
