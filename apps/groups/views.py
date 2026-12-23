"""Pages of the server groups: the list, a new group, its members, editing and settings, joining,
leaving, the lead, a planned switch of the relay."""

from typing import Any

from django.contrib import messages
from django.db import transaction
from django.db.models import Max, QuerySet
from django.forms import ModelForm
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views import View
from django.views.generic import CreateView, DetailView, FormView, ListView, UpdateView

from apps.accounts.permissions import SectionRequiredMixin
from apps.accounts.services.access import Section
from apps.groups.errors import GroupError, GroupErrorCode
from apps.groups.forms import GroupEditForm, GroupForm, GroupSettingsForm
from apps.groups.models import GroupMember, GroupRouting, ServerGroup
from apps.groups.services.addressing import DomainCheck, client_host
from apps.groups.services.handover import key_operations, start_handover
from apps.groups.services.membership import (
    cancel_join,
    create_group,
    delete_group,
    join_failed,
    joining_operations,
    leave_failed,
    live_keys,
    port_taken,
    retry_join,
    retry_leave,
    servers_without_awg,
    standalone_instances,
    start_install,
    start_join,
    start_leave,
    stay_in_group,
    update_group,
)
from apps.groups.services.replication import catch_ups
from apps.groups.services.settings import changing_settings
from apps.groups.tasks import check_group_domain
from apps.keys.services.counts import InstanceKeyCount
from apps.protocols.models import ProtocolInstance
from apps.relays.errors import RelayError
from apps.relays.forms import SplitEntryForm, SplitListModeForm, SplitSourceForm
from apps.relays.models import Relay
from apps.relays.services.health import GroupHealth
from apps.relays.services.routing import start_routing
from apps.relays.services.switch import last_switch, start_switch


class GroupListView(SectionRequiredMixin, ListView):  # type: ignore[type-arg]
    section = Section.SERVERS
    whole_zone_only = True
    template_name = "groups/list.html"
    context_object_name = "groups"

    def get_queryset(self) -> QuerySet[ServerGroup]:
        return ServerGroup.objects.prefetch_related("members__instance__server").order_by("name")


class GroupCreateView(SectionRequiredMixin, CreateView):  # type: ignore[type-arg]
    section = Section.SERVERS
    whole_zone_only = True
    form_class = GroupForm
    template_name = "groups/form.html"

    def form_valid(self, form: "ModelForm[ServerGroup]") -> HttpResponse:
        try:
            group = create_group(
                form.save(commit=False),
                form.cleaned_data["leader"],
                actor=self.member,
                ip=self.client_ip,
            )
        except GroupError as error:
            form.add_error(None, error.message)
            return self.form_invalid(form)
        return redirect("groups:detail", pk=group.pk)


class GroupEditView(SectionRequiredMixin, UpdateView):  # type: ignore[type-arg]
    """The name, domain and relay of a group; its keys follow a new address."""

    section = Section.SERVERS
    whole_zone_only = True

    model = ServerGroup
    form_class = GroupEditForm
    template_name = "groups/edit.html"
    context_object_name = "group"

    def form_valid(self, form: "ModelForm[ServerGroup]") -> HttpResponse:
        try:
            moved = update_group(form.save(commit=False), actor=self.member, ip=self.client_ip)
        except GroupError as error:
            form.add_error(None, f"{error.message} {error.hint}")
            return self.form_invalid(form)
        if moved:
            text = ngettext(
                "The group is saved; %(count)d key moved to the new address.",
                "The group is saved; %(count)d keys moved to the new address.",
                moved,
            )
            messages.success(self.request, text % {"count": moved})
        else:
            messages.success(self.request, _("The group is saved."))
        return redirect("groups:detail", pk=self.object.pk)


class GroupDetailView(SectionRequiredMixin, DetailView):  # type: ignore[type-arg]
    """The members of a group, the standalone servers that may join it and those without AWG.

    The operations under way that a change of the group waits for are listed with links: joins
    and installs, the catch-ups of lagging members, and the key operations that hold the lead;
    the last planned switch of the relay is shown with its result, a split the relay cannot take
    yet says why, and a split group shows its network list with the moment a list was last
    taken. `?leader_leaves=1` (after a leading
    server was asked to leave) offers to hand the lead to another member first.
    """

    section = Section.SERVERS
    whole_zone_only = True

    model = ServerGroup
    template_name = "groups/detail.html"
    context_object_name = "group"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        group: ServerGroup = self.object
        # A server cannot be both the relay of the group and a member: they share the port.
        candidates = [
            (instance, live_keys(instance))
            for instance in standalone_instances()
            if instance.port == group.port and instance.server_id != group.relay_id
        ]
        relay = Relay.objects.filter(server_id=group.relay_id).first() if group.relay_id else None
        health = relay.group_health(group.port) if relay else None
        refusal = relay.split_refusal if relay and relay.installed else None
        members = list(group.members.select_related("instance__server", "quarantine"))
        leader = next((member for member in members if member.leading), None)
        catching_up = catch_ups(group)
        domain_checking, domain_warnings = _domain_check(group)
        return super().get_context_data(
            members=[
                (
                    member,
                    *_seen_by_relay(member, health),
                    leave_failed(member),
                    join_failed(member),
                    catching_up.get(member.pk),
                )
                for member in members
            ],
            successors=[member for member in members if _may_lead(member)],
            leader_leaves=bool(self.request.GET.get("leader_leaves")) and len(members) > 1,
            joining=list(joining_operations(group)),
            key_operations=list(key_operations(leader.instance.source)) if leader else [],
            relay=relay,
            health=health,
            split_refusal=RelayError(refusal) if refusal else None,
            last_switch=last_switch(group),
            client_host=client_host(group),
            domain_checking=domain_checking,
            domain_warnings=domain_warnings,
            candidates=candidates,
            bare_servers=[
                (server, port_taken(server, group.port)) for server in servers_without_awg()
            ],
            split_sources=group.split_sources.select_related("network_list").defer(
                "network_list__networks"
            ),
            lists_taken=group.split_sources.filter(enabled=True).aggregate(
                taken=Max("network_list__updated_at")
            )["taken"],
            list_mode_form=SplitListModeForm(instance=group),
            source_form=SplitSourceForm(group=group),
            entry_form=SplitEntryForm(group=group),
            **kwargs,
        )


def _domain_check(group: ServerGroup) -> tuple[bool, list[str]]:
    """Whether the domain is still being checked, and the warnings of the last check.

    A missing check is queued, not awaited.
    """
    check = DomainCheck(group)
    checking = check.needed and check.answers() is None
    if checking:
        transaction.on_commit(lambda: check_group_domain.delay(group.pk))
    return checking, check.warnings()


def _may_lead(member: GroupMember) -> bool:
    """Whether the page offers to make the member leading; the operation checks it again."""
    return not member.leading and member.joined and not member.lagging


def _seen_by_relay(
    member: GroupMember, health: GroupHealth | None
) -> tuple[bool | None, bool, bool]:
    """Whether the relay reaches the member (None: unknown), whether it is the active one and
    whether, being active, it answers none of the clients."""
    if health is None:
        return None, False, False
    active = health.active is not None and health.active.id == member.pk
    return health.reachable(member.pk), active, active and health.unanswered


class GroupJoinView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, pk: int, instance_pk: int) -> HttpResponse:
        group = get_object_or_404(self.zone.groups(), pk=pk)
        instance = get_object_or_404(ProtocolInstance, pk=instance_pk)
        try:
            start_join(group, instance, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=group.pk)


class GroupInstallView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, pk: int, server_pk: int) -> HttpResponse:
        group = get_object_or_404(self.zone.groups(), pk=pk)
        server = get_object_or_404(self.zone.servers(), pk=server_pk)
        try:
            start_install(group, server, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=group.pk)


class GroupJoinRetryView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            retry_join(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupJoinCancelView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            cancel_join(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupLeaveView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            start_leave(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            if error.code == GroupErrorCode.LEADER_LEAVES:
                # The group page shows the error with the members that may take the lead.
                url = reverse("groups:detail", kwargs={"pk": member.group_id})
                return redirect(f"{url}?leader_leaves=1#leader-leaves")
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupLeaveRetryView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            retry_leave(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupStayView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            stay_in_group(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        else:
            messages.success(
                request,
                _("The server stays in the group; the panel is copying the group files onto it."),
            )
        return redirect("groups:detail", pk=member.group_id)


class GroupHandoverView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            start_handover(member, user=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupSwitchView(SectionRequiredMixin, View):
    """The relay sends the clients of the group to the member, for maintenance of the active one."""

    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, member_pk: int) -> HttpResponse:
        member = get_object_or_404(GroupMember, pk=member_pk)
        try:
            start_switch(member, user=self.member, ip=self.client_ip)
        except RelayError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=member.group_id)


class GroupRoutingView(SectionRequiredMixin, View):
    """Moves the group between forward and split routing on its relay, in the background."""

    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        group = get_object_or_404(self.zone.groups(), pk=pk)
        routing = request.POST.get("routing", "")
        if routing not in GroupRouting.values:
            return redirect("groups:detail", pk=group.pk)
        try:
            start_routing(group, GroupRouting(routing), user=self.member, ip=self.client_ip)
        except RelayError as error:
            messages.error(request, f"{error.message} {error.hint}")
        return redirect("groups:detail", pk=group.pk)


class GroupDeleteView(SectionRequiredMixin, View):
    section = Section.SERVERS
    whole_zone_only = True

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        group = get_object_or_404(self.zone.groups(), pk=pk)
        try:
            delete_group(group, actor=self.member, ip=self.client_ip)
        except GroupError as error:
            messages.error(request, f"{error.message} {error.hint}")
            return redirect("groups:detail", pk=group.pk)
        messages.success(request, _("The group is deleted; its leading server stays as it is."))
        return redirect("groups:list")


class GroupSettingsView(SectionRequiredMixin, FormView):  # type: ignore[type-arg]
    """The protocol settings of every member of a group; saving starts the operation."""

    section = Section.SERVERS
    whole_zone_only = True

    template_name = "groups/settings.html"
    form_class = GroupSettingsForm

    @cached_property
    def group(self) -> ServerGroup:
        return get_object_or_404(self.zone.groups(), pk=self.kwargs["pk"])

    def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        return self._without_leader(request) or super().get(request, *args, **kwargs)

    def post(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        return self._without_leader(request) or super().post(request, *args, **kwargs)

    def _without_leader(self, request: HttpRequest) -> HttpResponse | None:
        """Back to the group page if it has no leading server to take the settings from."""
        if self.group.leader is not None:
            return None
        messages.error(request, _("The group has no leading server."))
        return redirect("groups:detail", pk=self.group.pk)

    def get_form_kwargs(self) -> dict[str, Any]:
        return {**super().get_form_kwargs(), "group": self.group}

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        form: GroupSettingsForm = kwargs.get("form") or self.get_form()
        keys = InstanceKeyCount.of(form.instance.source)
        return super().get_context_data(
            group=self.group,
            instance=form.instance,
            keys=keys.total,
            imported=keys.imported,
            busy=changing_settings(self.group),
            **kwargs,
        )

    def form_valid(self, form: GroupSettingsForm) -> HttpResponse:
        try:
            operation = form.start(self.member, self.client_ip)
        except GroupError as error:
            form.add_error(None, f"{error.message} {error.hint}")
            return self.form_invalid(form)
        return redirect("operations:detail", pk=operation.pk)
