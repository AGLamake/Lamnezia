"""Rules for keys and plans: whose addresses the agent gets and when it gets them again."""

import json
from collections.abc import Callable
from itertools import count

import pytest
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.cascade.models import CascadeAgent, CascadeRule, RuleAction, RuleAudience, RuleKey
from apps.cascade.receivers import SyncBatch
from apps.cascade.services.config import CascadePlan
from apps.cascade.tests.conftest import instance_on
from apps.keys.models import AccessKey, KeyStatus
from apps.keys.signals import key_replaced
from apps.plans.models import Plan
from apps.plans.tests.factories import PlanFactory, UserLimitsFactory
from apps.protocols.models import ProtocolInstance
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory

pytestmark = pytest.mark.django_db

SyncedBy = Callable[[Callable[[], object]], set[int]]

_numbers = count(1)


@pytest.fixture
def awg(server: Server) -> ProtocolInstance:
    """The AmneziaWG of a server whose agent is installed."""
    CascadeAgent.objects.create(server=server, installed_at=timezone.now())
    return server.instances.get()


@pytest.fixture
def synced_by(monkeypatch: pytest.MonkeyPatch) -> SyncedBy:
    """Do something and tell which servers it asked to sync."""
    asked: list[set[int]] = []
    monkeypatch.setattr(SyncBatch, "add", asked.append)

    def runner(change: Callable[[], object]) -> set[int]:
        asked.clear()
        change()
        return set().union(*asked)

    return runner


@pytest.fixture
def plan() -> Plan:
    found: Plan = PlanFactory()
    return found


def key_on(
    instance: ProtocolInstance,
    address: str | None,
    user: User | None = None,
    status: KeyStatus = KeyStatus.ACTIVE,
) -> AccessKey:
    return AccessKey.objects.create(
        source=instance.source,
        client_ip=address,
        user=user,
        status=status,
        public_key=f"key {next(_numbers)}",
    )


def subscriber(plan: Plan) -> User:
    user: User = UserLimitsFactory(plan=plan).user
    return user


def rule_for_keys(server: Server, *keys: AccessKey) -> CascadeRule:
    rule = CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, audience=RuleAudience.KEYS
    )
    for key in keys:
        RuleKey.objects.create(rule=rule, key=key)
    return rule


def rule_for_plan(server: Server, plan: Plan) -> CascadeRule:
    return CascadeRule.objects.create(
        server=server, action=RuleAction.BLOCK, audience=RuleAudience.PLAN, plan=plan
    )


def clients(rule: CascadeRule) -> list[str]:
    files = CascadePlan.of(rule.server).files
    [found] = [item for item in json.loads(files["config.json"])["rules"] if item["selected"]]
    assert found["number"] == rule.pk
    return files[f"clients-{rule.pk}.txt"].decode().splitlines()


def test_a_rule_for_keys_has_only_their_addresses(awg: ProtocolInstance) -> None:
    wireguard = instance_on(awg.server, "amnezia-wireguard", subnet="10.8.3.0/24")
    xray = instance_on(awg.server, "amnezia-xray", subnet="")
    elsewhere = instance_on(ServerFactory(), "amnezia-awg2", subnet="10.8.1.0/24")
    key_on(awg, "10.8.1.9")

    rule = rule_for_keys(
        awg.server,
        key_on(awg, "10.8.1.2"),
        key_on(wireguard, "10.8.3.2"),
        key_on(xray, None),
        key_on(elsewhere, "10.8.1.7"),
    )

    assert clients(rule) == ["1 10.8.1.2", "3 10.8.3.2"]


def test_a_rule_for_a_plan_has_the_keys_of_its_users(awg: ProtocolInstance, plan: Plan) -> None:
    anna = subscriber(plan)
    key_on(awg, "10.8.1.2", anna)
    key_on(awg, "10.8.1.3", anna)
    key_on(awg, "10.8.1.4", subscriber(PlanFactory()))
    key_on(awg, "10.8.1.5", UserFactory())
    key_on(awg, "10.8.1.6")

    assert clients(rule_for_plan(awg.server, plan)) == ["1 10.8.1.2", "1 10.8.1.3"]


def test_only_a_revoked_key_or_one_not_issued_yet_has_no_place(awg: ProtocolInstance) -> None:
    keys = [
        key_on(awg, f"10.8.1.{number}", status=status)
        for number, status in enumerate(
            (KeyStatus.DISABLED_LIMIT, KeyStatus.REVOKING, KeyStatus.REVOKED), start=2
        )
    ]

    rule = rule_for_keys(awg.server, *keys, key_on(awg, None, status=KeyStatus.ISSUING))

    assert clients(rule) == ["1 10.8.1.2", "1 10.8.1.3"]


def test_a_rule_whose_last_key_is_deleted_is_for_nobody(awg: ProtocolInstance) -> None:
    key = key_on(awg, "10.8.1.2")
    rule = rule_for_keys(awg.server, key)

    key.delete()

    assert clients(rule) == []


def test_a_rule_for_everyone_has_no_clients_file(awg: ProtocolInstance) -> None:
    CascadeRule.objects.create(server=awg.server, action=RuleAction.DIRECT)

    files = CascadePlan.of(awg.server).files

    assert list(files) == ["config.json"]
    assert json.loads(files["config.json"])["rules"][0]["selected"] is False


def test_a_rule_for_a_plan_names_it(awg: ProtocolInstance) -> None:
    with pytest.raises(IntegrityError):
        CascadeRule.objects.create(
            server=awg.server, action=RuleAction.BLOCK, audience=RuleAudience.PLAN
        )


def test_another_plan_moves_the_client_and_syncs(
    awg: ProtocolInstance, plan: Plan, synced_by: SyncedBy
) -> None:
    anna = subscriber(PlanFactory())
    key_on(awg, "10.8.1.2", anna)
    rule = rule_for_plan(awg.server, plan)
    anna.limits.plan = plan

    assert synced_by(lambda: anna.limits.save(update_fields=["plan"])) == {awg.server_id}
    assert clients(rule) == ["1 10.8.1.2"]
    assert synced_by(lambda: anna.limits.save(update_fields=["max_keys"])) == set()


def test_a_deleted_user_leaves_the_rule_of_the_plan(
    awg: ProtocolInstance, plan: Plan, synced_by: SyncedBy
) -> None:
    anna = subscriber(plan)
    key_on(awg, "10.8.1.2", anna)
    rule = rule_for_plan(awg.server, plan)

    assert synced_by(anna.delete) == {awg.server_id}
    assert clients(rule) == []


def test_another_address_of_a_key_syncs(awg: ProtocolInstance, synced_by: SyncedBy) -> None:
    key = key_on(awg, "10.8.1.2")
    rule = rule_for_keys(awg.server, key)
    key.client_ip = "10.8.1.8"

    assert synced_by(lambda: key.save(update_fields=["client_ip"])) == {awg.server_id}
    assert clients(rule) == ["1 10.8.1.8"]
    assert synced_by(lambda: key.save(update_fields=["name"])) == set()


def test_a_key_syncs_no_server_whose_rules_are_for_everyone(
    awg: ProtocolInstance, synced_by: SyncedBy
) -> None:
    CascadeRule.objects.create(server=awg.server, action=RuleAction.DIRECT)

    assert synced_by(lambda: key_on(awg, "10.8.1.2")) == set()


def test_a_key_put_into_a_rule_or_taken_out_syncs(
    awg: ProtocolInstance, synced_by: SyncedBy
) -> None:
    rule, key = rule_for_keys(awg.server), key_on(awg, "10.8.1.2")

    assert synced_by(lambda: RuleKey.objects.create(rule=rule, key=key)) == {awg.server_id}
    assert synced_by(key.delete) == {awg.server_id}


def test_the_rules_of_a_key_go_on_with_the_one_in_its_place(awg: ProtocolInstance) -> None:
    old, new = key_on(awg, "10.8.1.2"), key_on(awg, "10.8.1.3")
    rule, other = rule_for_keys(awg.server, old), rule_for_keys(awg.server)

    key_replaced.send(KeyStatus, old=old, new=new)

    assert set(rule.keys.all()) == {old, new}
    assert not other.keys.exists()


def test_a_plan_of_a_rule_is_not_deleted(awg: ProtocolInstance, plan: Plan, client: Client) -> None:
    rule_for_plan(awg.server, plan)
    client.force_login(UserFactory(role=Role.ADMIN))

    response = client.post(reverse("plans:delete", args=[plan.pk]), follow=True)

    assert Plan.objects.filter(pk=plan.pk).exists()
    assert "Cascade rules are for this plan" in response.content.decode()
