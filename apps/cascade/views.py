"""Buttons of the cascade card on the server page: install, update and remove the agent."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views import View

from apps.accounts.permissions import SectionRequiredMixin
from apps.accounts.services.access import Section
from apps.cascade.errors import CascadeError
from apps.cascade.services.deployment import INSTALL_KIND, REMOVE_KIND, UPDATE_KIND, start


class CascadeActionView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True
    kind = ""

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        """`confirmed` names the other containers the card listed when its button was pressed."""
        server = get_object_or_404(self.zone.servers(), pk=pk)
        confirmed = request.POST.getlist("confirmed")
        try:
            operation = start(
                self.kind, server, user=self.member, ip=self.client_ip, confirmed=confirmed
            )
        except CascadeError as error:
            messages.error(request, f"{error.message} {error.hint}")
            return redirect("servers:detail", pk=server.pk)
        return redirect("operations:detail", pk=operation.pk)


class CascadeInstallView(CascadeActionView):
    kind = INSTALL_KIND


class CascadeUpdateView(CascadeActionView):
    kind = UPDATE_KIND


class CascadeRemoveView(CascadeActionView):
    kind = REMOVE_KIND
