"""The form of a cascade rule: whose traffic, where to, through which exits, and what to do while
they fail."""

import re
from collections.abc import Iterator
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.containers import WG_CONTAINERS
from amnezia_core.errors import CascadeFormatError
from amnezia_core.split_lists import SourceFormat, SplitListError
from apps.cascade.models import (
    CascadeRule,
    Exit,
    ExitQuerySet,
    FailurePolicy,
    RuleAction,
    RuleAudience,
)
from apps.cascade.rule_fields import DomainsField, KeysField
from apps.cascade.services.groups import held_sources, split_group
from apps.cascade.services.rules import MAX_EXITS, RuleDraft
from apps.core.fields import http_url
from apps.keys.models import AccessKey, KeyStatus
from apps.netlists.models import ListFormat, ListKind, NetworkList
from apps.plans.models import Plan
from apps.protocols.models import ProtocolInstance
from apps.servers.models import Server

EXIT_FIELDS = tuple(f"exit_{number}" for number in range(1, MAX_EXITS + 1))
_EVERYWHERE = "all"
_CHOSEN = "chosen"
_WHERE = ((_EVERYWHERE, _("all traffic")), (_CHOSEN, _("chosen networks and domains")))
_CODES = re.compile(r"[\s,;]+")
EXIT_NOT_READY = _(
    "The exit server does not know this server yet: press “Add the peer” next to the exit on the "
    "server page and wait for the operation."
)


class RuleForm(forms.Form):
    """A valid form has the rule in `draft`."""

    draft: RuleDraft

    audience = forms.ChoiceField(
        label=_("Whose traffic"),
        choices=RuleAudience.choices,
        widget=forms.Select(attrs={"x-model": "audience"}),
    )
    keys = KeysField(
        AccessKey.objects.none(),
        label=_("Keys"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    plan = forms.ModelChoiceField(Plan.objects.all(), label=_("Plan"), required=False)
    where = forms.ChoiceField(
        label=_("Where to"),
        choices=_WHERE,
        widget=forms.Select(attrs={"x-model": "where"}),
    )
    countries = forms.CharField(
        label=_("Countries"),
        required=False,
        help_text=_("Two-letter codes separated by commas: RU, KZ."),
    )
    systems = forms.CharField(
        label=_("Autonomous systems"),
        required=False,
        help_text=_("Numbers separated by commas: AS13335, AS15169."),
    )
    networks = forms.CharField(
        label=_("Own networks"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4, "spellcheck": "false"}),
        help_text=_("IPv4 networks or addresses, one per line."),
    )
    domains = DomainsField()
    lists = forms.ModelMultipleChoiceField(
        NetworkList.objects.filter(kind__in=(ListKind.URL, ListKind.OWN)),
        label=_("Lists of the panel"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    list_url = forms.CharField(
        label=_("Address of another list"), required=False, max_length=500, validators=[http_url]
    )
    list_format = forms.ChoiceField(
        label=_("Format of that list"), choices=ListFormat.choices, required=False
    )
    action = forms.ChoiceField(
        label=_("What to do"),
        choices=RuleAction.choices,
        widget=forms.Select(attrs={"x-model": "action"}),
    )
    balance = forms.BooleanField(
        label=_("Share the clients among the exits"),
        required=False,
        help_text=_(
            "A new client goes to the exit with the least load and stays there. Without this the "
            "traffic goes through the first exit that works."
        ),
    )
    on_failure = forms.ChoiceField(
        label=_("While the exit does not work"),
        choices=FailurePolicy.choices,
        required=False,
        help_text=_("“Straight out” shows the address of this server to the sites."),
    )

    def __init__(self, *args: Any, server: Server, rule: CascadeRule | None, **kwargs: Any) -> None:
        kwargs["initial"] = _initial(rule) if rule else _DEFAULTS
        super().__init__(*args, **kwargs)
        self._server = server
        self.fields["keys"].queryset = _keys_of(server)  # type: ignore[attr-defined]
        exits = exits_of(server)
        for number, name in enumerate(EXIT_FIELDS, start=1):
            label = _("Exit") if number == 1 else _("Next exit %(number)d") % {"number": number}
            self.fields[name] = forms.ModelChoiceField(exits, label=label, required=False)

    @property
    def exit_fields(self) -> list[forms.BoundField]:
        return [self[name] for name in EXIT_FIELDS]

    @property
    def shown(self) -> dict[str, str]:
        """The choices that open parts of the page; a value that is not a choice is not repeated,
        as the page puts them in a script."""
        found = {}
        for name in ("audience", "where", "action"):
            values = [value for value, _label in self.fields[name].choices]  # type: ignore[attr-defined]
            found[name] = next((v for v in values if v == self[name].value()), values[0])
        return found

    def clean_countries(self) -> list[NetworkList]:
        return self._coded(ListKind.COUNTRY, "countries")

    def clean_systems(self) -> list[NetworkList]:
        return self._coded(ListKind.ASN, "systems")

    def clean_networks(self) -> tuple[str, ...]:
        text = self.cleaned_data["networks"]
        if not text.strip():
            return ()
        try:
            return tuple(str(network) for network in SourceFormat.CIDR.parse(text))
        except SplitListError as error:
            message = _("Enter IPv4 networks, one per line.")
            raise forms.ValidationError(message) from error

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if self.errors:
            return data
        self._check_audience(data)
        everywhere = data["where"] == _EVERYWHERE
        lists = () if everywhere else tuple(self._lists(data))
        networks = () if everywhere else data["networks"]
        domains = () if everywhere else data["domains"]
        if not (everywhere or lists or networks or domains):
            message = _("Choose at least one country, system, network, domain or list.")
            self.add_error("where", message)
        exits = self._exits(data) if data["action"] == RuleAction.EXITS else ()
        if self.errors:
            return data
        audience = data["audience"]
        self.draft = RuleDraft(
            audience=audience,
            action=data["action"],
            on_failure=(exits and data["on_failure"]) or FailurePolicy.BLOCK,
            everywhere=everywhere,
            plan=data["plan"] if audience == RuleAudience.PLAN else None,
            keys=tuple(data["keys"]) if audience == RuleAudience.KEYS else (),
            networks=networks,
            domains=domains,
            lists=lists,
            exits=exits,
            balance=bool(exits) and data["balance"],
        )
        return data

    def _coded(self, kind: ListKind, field: str) -> list[NetworkList]:
        """The lists by the codes typed in the field, not saved yet."""
        found = {}
        for code in filter(None, _CODES.split(self.cleaned_data[field])):
            network_list = NetworkList(kind=kind, code=code)
            try:
                network_list.clean()
            except forms.ValidationError as error:
                raise forms.ValidationError(error.messages) from error
            found[network_list.code] = network_list
        return list(found.values())

    def _check_audience(self, data: dict[str, Any]) -> None:
        if data["audience"] == RuleAudience.KEYS and not data["keys"]:
            self.add_error("keys", _("Choose at least one key."))
        if data["audience"] == RuleAudience.PLAN and data["plan"] is None:
            self.add_error("plan", _("Choose a plan."))
        # Last: an error on the audience drops it from the data.
        chosen = data.get("audience", RuleAudience.ALL) != RuleAudience.ALL
        group = split_group(self._server.pk) if chosen else None
        if group is not None:
            message = _(
                "The group “%(group)s” routes split: the server sees all its clients as one, so "
                "a rule works only for all clients."
            )
            self.add_error("audience", message % {"group": group.name})

    @staticmethod
    def _lists(data: dict[str, Any]) -> Iterator[NetworkList]:
        yield from data["countries"]
        yield from data["systems"]
        yield from data["lists"]
        if data["list_url"]:
            list_format = data["list_format"] or ListFormat.CIDR
            yield NetworkList(kind=ListKind.URL, url=data["list_url"], format=list_format)

    def _exits(self, data: dict[str, Any]) -> tuple[Exit, ...]:
        """The chosen exits in order; what the agent would not take becomes an error."""
        exits = tuple(data[name] for name in EXIT_FIELDS if data[name] is not None)
        ways = [data["balance"], data["on_failure"] == FailurePolicy.NEXT]
        if not exits:
            self.add_error("exit_1", _("Choose an exit."))
        elif len(set(exits)) < len(exits):
            self.add_error("exit_1", _("Choose each exit once."))
        elif sum(ways) != (len(exits) > 1):
            message = _(
                "Several exits need either “next exit” or sharing the clients, not both; one exit "
                "needs neither."
            )
            self.add_error("on_failure", message)
        for name in EXIT_FIELDS:
            if data.get(name) is not None:  # a field with an error is no longer in the data
                self._check_exit(name, data[name])
        return exits

    def _check_exit(self, field: str, way: Exit) -> None:
        if not ready_for(way, self._server):
            self.add_error(field, EXIT_NOT_READY)


def exits_of(server: Server) -> "ExitQuerySet":
    """The exits a rule of the server may name."""
    return Exit.objects.offered_to(server.pk).exclude(instance__server=server)


def ready_for(way: Exit, server: Server) -> bool:
    """Whether the agent of the server would take the exit now."""
    try:
        way.to_core_for(server.pk)
    except CascadeFormatError:
        return False
    return True


_DEFAULTS = {
    "audience": RuleAudience.ALL.value,
    "where": _EVERYWHERE,
    "action": RuleAction.EXITS.value,
    "on_failure": FailurePolicy.BLOCK.value,
}


def _initial(rule: CascadeRule) -> dict[str, Any]:
    lists = list(rule.lists.all())
    shared = [item.pk for item in lists if item.kind in (ListKind.URL, ListKind.OWN)]
    exits = rule.steps.values_list("exit_id", flat=True)
    return {
        "audience": rule.audience,
        "keys": [key.pk for key in rule.keys.all()],
        "plan": rule.plan_id,
        "where": _EVERYWHERE if rule.everywhere else _CHOSEN,
        "countries": ", ".join(str(item) for item in lists if item.kind == ListKind.COUNTRY),
        "systems": ", ".join(str(item) for item in lists if item.kind == ListKind.ASN),
        "networks": "\n".join(rule.networks),
        "domains": "\n".join(rule.domains),
        "lists": shared,
        "action": rule.action,
        "balance": rule.balance,
        "on_failure": rule.on_failure,
        **dict(zip(EXIT_FIELDS, exits, strict=False)),
    }


def _keys_of(server: Server) -> Any:
    """The keys the agent can tell apart: those of AmneziaWG and WireGuard."""
    instances = ProtocolInstance.objects.filter(server=server, container__in=WG_CONTAINERS)
    sources = held_sources(instances.only("pk"))
    keys = AccessKey.objects.filter(source__in=sources).exclude(status=KeyStatus.REVOKED)
    return keys.select_related("user").order_by("name", "pk")
