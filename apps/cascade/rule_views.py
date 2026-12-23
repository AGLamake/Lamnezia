"""Pages of the cascade rules and of the exits of the whole panel."""

from typing import Any

from django.contrib import messages
from django.forms import ModelForm
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.views import View
from django.views.generic import FormView, TemplateView, UpdateView

from apps.accounts.permissions import SectionRequiredMixin
from apps.accounts.services.access import Section
from apps.audit.services import journal as audit
from apps.cascade.exit_forms import ExitLimitsForm
from apps.cascade.models import CascadeAgent, CascadeRule, Exit
from apps.cascade.rule_forms import RuleForm
from apps.cascade.services.exit_cards import exit_cards
from apps.cascade.services.rules import delete_rule, move_rule, save_rule
from apps.cascade.tasks import monitor_agent
from apps.cascade.views import CascadeCardView
from apps.servers.models import Server


class RuleFormView(SectionRequiredMixin, FormView):  # type: ignore[type-arg]
    """Add a rule to a server with the cascade, or change the one of `rule_id`."""

    section = Section.SERVERS
    whole_zone_only = True
    form_class = RuleForm
    template_name = "cascade/rule_form.html"

    @cached_property
    def server(self) -> Server:
        servers = self.zone.servers().filter(cascade_agent__installed_at__isnull=False)
        return get_object_or_404(servers, pk=self.kwargs["pk"])

    @cached_property
    def rule(self) -> CascadeRule | None:
        if "rule_id" not in self.kwargs:
            return None
        return get_object_or_404(self.server.cascade_rules, pk=self.kwargs["rule_id"])

    def get_form_kwargs(self) -> dict[str, Any]:
        kwargs = super().get_form_kwargs()
        del kwargs["initial"]
        return {**kwargs, "server": self.server, "rule": self.rule}

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        return super().get_context_data(server=self.server, rule=self.rule, **kwargs)

    def form_valid(self, form: RuleForm) -> HttpResponse:
        rule = self.rule or CascadeRule(server=self.server)
        save_rule(rule, form.draft, user=self.member, ip=self.client_ip)
        messages.success(self.request, _("The rule is saved and goes to the server by itself."))
        return redirect(_card_of(self.server))


class RuleActionView(CascadeCardView):
    """A button of one rule on the card."""

    def post(self, request: HttpRequest, pk: int, **kwargs: int) -> HttpResponse:
        server = get_object_or_404(self.zone.servers(), pk=pk)
        self.change(get_object_or_404(server.cascade_rules, pk=kwargs["rule_id"]))
        return redirect(_card_of(server))

    def change(self, rule: CascadeRule) -> None:
        raise NotImplementedError


class RuleMoveView(RuleActionView):
    """Up with `up` in the form, otherwise down."""

    def change(self, rule: CascadeRule) -> None:
        move_rule(rule, up="up" in self.request.POST, user=self.member, ip=self.client_ip)


class RuleDeleteView(RuleActionView):
    def change(self, rule: CascadeRule) -> None:
        delete_rule(rule, user=self.member, ip=self.client_ip)
        messages.success(self.request, _("The rule is deleted."))


class ExitListView(SectionRequiredMixin, TemplateView):
    """Every exit of the panel with its state on the servers that use it."""

    section = Section.SERVERS
    whole_zone_only = True
    template_name = "cascade/exits.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        return super().get_context_data(cards=exit_cards(), **kwargs)


class ExitLimitsView(SectionRequiredMixin, UpdateView):  # type: ignore[type-arg]
    section = Section.SERVERS
    whole_zone_only = True
    model = Exit
    pk_url_kwarg = "exit_id"
    context_object_name = "exit"
    form_class = ExitLimitsForm
    template_name = "cascade/exit_limits.html"
    success_url = reverse_lazy("cascade:exits")

    def form_valid(self, form: "ModelForm[Exit]") -> HttpResponse:
        data = {name: form.cleaned_data[name] for name in form.changed_data}
        response = super().form_valid(form)
        audit.log(
            "cascade.exit_limits",
            actor=self.member,
            target=self.object,
            data=data,
            ip=self.client_ip,
        )
        messages.success(
            self.request, _("The limits are saved and go to the servers by themselves.")
        )
        return response


class ExitCheckView(SectionRequiredMixin, View):
    """Read the state of the exit now from every server that uses it."""

    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, exit_id: int) -> HttpResponse:
        way = get_object_or_404(Exit, pk=exit_id)
        agents = CascadeAgent.objects.filter(
            installed_at__isnull=False, server__cascade_rules__exits=way
        )
        for agent_id in agents.distinct().values_list("pk", flat=True):
            monitor_agent.delay(agent_id)
        messages.success(request, _("The panel asks the servers. Reload the page in a while."))
        return redirect("cascade:exits")


def _card_of(server: Server) -> str:
    return reverse("servers:detail", args=[server.pk]) + "#cascade"
