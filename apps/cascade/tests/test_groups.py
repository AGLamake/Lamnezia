"""The cascade on the servers of a server group: keys of the group on a member, the checks of
its relay, the split routing and the copy of the rules to the other members."""

import json
from ipaddress import IPv4Address

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.cascade.models import CascadeRule, Exit, ExitKind, RuleAction, RuleAudience, RuleKey
from apps.cascade.receivers import SyncBatch
from apps.cascade.services.config import CascadePlan
from apps.cascade.services.group_rules import Copied, copy_rules, rules_differ
from apps.cascade.services.groups import groups_with_chosen_clients
from apps.cascade.tests.conftest import instance_on, socks_exit
from apps.cascade.tests.exit_case import installed
from apps.groups.models import GroupMember, GroupRouting, MemberState, ServerGroup
from apps.keys.models import AccessKey, KeyStatus
from apps.protocols.models import ProtocolInstance
from apps.relays.models import PeerRole, ServicePeer
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory

pytestmark = pytest.mark.django_db


def member(group: ServerGroup, server: Server, *, leading: bool = False) -> ProtocolInstance:
    instance = server.instances.first() or instance_on(server, "amnezia-awg2", subnet="10.8.1.0/24")
    GroupMember.objects.create(
        group=group,
        instance=instance,
        priority=group.members.count(),
        leading=leading,
        state=MemberState.MEMBER,
    )
    return instance


@pytest.fixture
def group() -> ServerGroup:
    return ServerGroup.objects.create(name="Europe", port=55424)


@pytest.fixture
def leader(server: Server, group: ServerGroup) -> ProtocolInstance:
    installed(server)
    return member(group, server, leading=True)


@pytest.fixture
def follower(group: ServerGroup, leader: ProtocolInstance) -> ProtocolInstance:
    other: Server = ServerFactory(name="second")
    installed(other)
    return member(group, other)


def key_of(instance: ProtocolInstance, address: str = "10.8.1.2") -> AccessKey:
    return AccessKey.objects.create(
        source=instance.source,
        client_ip=address,
        public_key=f"key {address}",
        name=address,
        status=KeyStatus.ACTIVE,
    )


def rule_for(server: Server, *keys: AccessKey) -> CascadeRule:
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, audience=RuleAudience.KEYS
    )
    for key in keys:
        RuleKey.objects.create(rule=rule, key=key)
    return rule


def said(server: Server) -> list[tuple[str, list[str]]]:
    rules = CascadeRule.objects.filter(server=server).order_by("position", "pk")
    return [(rule.action, rule.networks) for rule in rules]


def test_a_member_takes_the_keys_of_the_leading_server(
    leader: ProtocolInstance, follower: ProtocolInstance
) -> None:
    rule = rule_for(follower.server, key_of(leader))

    files = CascadePlan.of(follower.server).files

    assert files[f"clients-{rule.pk}.txt"].decode().splitlines() == ["1 10.8.1.2"]


def test_a_change_of_a_key_of_the_group_syncs_the_members(
    leader: ProtocolInstance, follower: ProtocolInstance, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = key_of(leader)
    rule_for(follower.server, key)
    asked: list[set[int]] = []
    monkeypatch.setattr(SyncBatch, "add", asked.append)
    key.client_ip = "10.8.1.9"

    key.save(update_fields=["client_ip"])

    assert set().union(*asked) == {follower.server_id}


def test_the_ping_of_the_relay_through_a_member_passes_the_rules(
    group: ServerGroup, leader: ProtocolInstance
) -> None:
    assert "relay_checks" not in json.loads(CascadePlan.of(leader.server).files["config.json"])
    group.relay = ServerFactory()
    group.routing = GroupRouting.SPLIT
    group.save()
    ServicePeer.objects.create(
        group=group, role=PeerRole.UPLINK, public_key="uplink", address="10.8.1.254"
    )

    config = json.loads(CascadePlan.of(leader.server).files["config.json"])

    [check] = config["relay_checks"]
    assert (check["entry"], IPv4Address(check["source"])) == (1, IPv4Address("10.8.1.254"))
    assert check["target"] == "1.1.1.1"


def test_a_split_group_takes_no_rule_for_keys(
    client: Client, admin: User, group: ServerGroup, leader: ProtocolInstance
) -> None:
    group.routing = GroupRouting.SPLIT
    group.save()
    client.force_login(admin)
    key = key_of(leader)
    url = reverse("cascade:rule-add", args=[leader.server_id])

    answer = client.post(
        url, {"audience": "keys", "keys": [key.pk], "where": "all", "action": "block"}
    )

    assert list(answer.context["form"].errors) == ["audience"]
    assert not CascadeRule.objects.exists()


def test_rules_for_keys_block_the_split_of_their_group(
    group: ServerGroup, leader: ProtocolInstance, follower: ProtocolInstance
) -> None:
    CascadeRule.objects.create(server=leader.server, action=RuleAction.BLOCK)
    assert list(groups_with_chosen_clients()) == []

    rule_for(follower.server, key_of(leader))

    assert list(groups_with_chosen_clients()) == [(group.pk, "second")]


def test_the_copy_gives_the_members_the_same_rules(
    leader: ProtocolInstance, follower: ProtocolInstance, admin: User
) -> None:
    CascadeRule.objects.create(server=follower.server, action=RuleAction.DIRECT, position=1)
    key = key_of(leader)
    rule = rule_for(leader.server, key)
    CascadeRule.objects.create(
        server=leader.server, action=RuleAction.DIRECT, position=rule.position + 1
    )
    assert rules_differ(leader.server_id, [follower.server])

    copied = copy_rules(leader.server, user=admin)

    assert copied == Copied((follower.server,))
    assert said(follower.server) == said(leader.server)
    assert not rules_differ(leader.server_id, [follower.server])
    [copy] = CascadeRule.objects.filter(server=follower.server, audience=RuleAudience.KEYS)
    assert list(copy.keys.all()) == [key]


def test_each_member_goes_out_through_its_own_warp(
    leader: ProtocolInstance, follower: ProtocolInstance, admin: User
) -> None:
    own = Exit.objects.create(name="warp a", kind=ExitKind.WARP, server=leader.server)
    its = Exit.objects.create(name="warp b", kind=ExitKind.WARP, server=follower.server)
    shared = socks_exit("shared")
    rule = CascadeRule.objects.create(
        server=leader.server, action=RuleAction.EXITS, everywhere=True
    )
    rule.steps.create(exit=shared, position=0)
    rule.steps.create(exit=own, position=1)

    copy_rules(leader.server, user=admin)

    [copy] = CascadeRule.objects.filter(server=follower.server)
    assert [step.exit for step in copy.steps.order_by("position")] == [shared, its]
    assert not rules_differ(leader.server_id, [follower.server])


@pytest.mark.parametrize("why", ["no cascade", "no warp", "split"])
def test_a_member_that_cannot_take_the_rules_keeps_its_own(
    group: ServerGroup,
    leader: ProtocolInstance,
    follower: ProtocolInstance,
    admin: User,
    why: str,
) -> None:
    kept = CascadeRule.objects.create(server=follower.server, action=RuleAction.BLOCK)
    if why == "split":
        group.routing = GroupRouting.SPLIT
        group.save()
        rule_for(leader.server, key_of(leader))
    elif why == "no warp":
        warp = Exit.objects.create(name="warp", kind=ExitKind.WARP, server=leader.server)
        rule = CascadeRule.objects.create(
            server=leader.server, action=RuleAction.EXITS, everywhere=True
        )
        rule.steps.create(exit=warp, position=0)
    else:
        follower.server.cascade_agent.delete()

    copied = copy_rules(leader.server, user=admin)

    assert [server for server, _ in copied.skipped] == [follower.server]
    assert not copied.servers
    assert list(CascadeRule.objects.filter(server=follower.server)) == [kept]


def test_the_card_offers_the_copy_to_the_group(
    client: Client, admin: User, leader: ProtocolInstance, follower: ProtocolInstance
) -> None:
    CascadeRule.objects.create(server=leader.server, action=RuleAction.BLOCK)
    client.force_login(admin)
    card = reverse("servers:detail", args=[leader.server_id])
    assert "Other servers of the group have different rules." in client.get(card).text

    answer = client.post(reverse("cascade:rules-copy", args=[leader.server_id]), follow=True)

    assert "The rules are copied to: second." in answer.text
    assert "different rules" not in answer.text


def test_a_server_outside_a_group_copies_nothing(server: Server, admin: User) -> None:
    installed(server)

    assert copy_rules(server, user=admin) == Copied()


def test_the_copy_takes_the_domains_of_a_rule(
    leader: ProtocolInstance, follower: ProtocolInstance, admin: User
) -> None:
    CascadeRule.objects.create(
        server=leader.server, action=RuleAction.BLOCK, everywhere=False, domains=["a.example"]
    )
    CascadeRule.objects.create(
        server=follower.server, action=RuleAction.BLOCK, everywhere=False, domains=["b.example"]
    )
    assert rules_differ(leader.server_id, [follower.server])

    copy_rules(leader.server, user=admin)

    assert CascadeRule.objects.get(server=follower.server).domains == ["a.example"]
    assert not rules_differ(leader.server_id, [follower.server])
