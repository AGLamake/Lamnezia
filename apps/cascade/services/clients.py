"""The clients of a cascade rule for keys or a plan, by their addresses in the tunnel."""

from collections.abc import Mapping
from ipaddress import IPv4Address

from django.db.models import Q

from amnezia_core.cascade_files import Client
from apps.cascade.models import CascadeRule, RuleAudience
from apps.keys.models import AccessKey, KeyStatus


def clients_of(rule: CascadeRule, entry_numbers: Mapping[str, int]) -> list[Client]:
    """The keys of the rule on the entries, given as the entry number by `source`.

    A disabled key stays, so the rule holds from the moment the key works again; so does one
    being revoked, which works until its server is changed.
    """
    keys = (
        AccessKey.objects.filter(_audience(rule), source__in=entry_numbers, client_ip__isnull=False)
        .exclude(status=KeyStatus.REVOKED)
        .values_list("source", "client_ip")
    )
    return [Client(entry_numbers[source], IPv4Address(address)) for source, address in keys]


def _audience(rule: CascadeRule) -> Q:
    if rule.audience == RuleAudience.PLAN:
        return Q(user__limits__plan=rule.plan_id)
    return Q(cascade_rule_uses__rule=rule)
