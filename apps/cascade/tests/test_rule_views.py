"""The pages of the cascade rules: the form, the list on the server card, and who may use them."""

from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.cascade.models import CascadeAgent, CascadeRule, Exit, RuleAction, RuleAudience
from apps.cascade.services.health import CascadeHealth
from apps.cascade.tests.conftest import instance_on, socks_exit
from apps.cascade.tests.exit_case import ExitServer, installed
from apps.keys.models import AccessKey, KeyStatus
from apps.netlists.models import ListKind, NetworkList
from apps.plans.models import Plan, UserLimits
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory

pytestmark = pytest.mark.django_db

DIRECT = {"audience": "all", "where": "all", "action": "direct"}
CHOSEN = {**DIRECT, "where": "chosen"}


@pytest.fixture
def page(client: Client, admin: User, server: Server) -> Client:
    installed(server)
    client.force_login(admin)
    return client


def add(page: Client, server: Server, **fields: Any) -> list[str]:
    """Send the form of a new rule; the errors it shows."""
    answer = page.post(reverse("cascade:rule-add", args=[server.pk]), fields)
    if answer.status_code == 302:
        assert answer["Location"].endswith("#cascade")
        return []
    form = answer.context["form"]
    return sorted(form.errors)


def key_on(server: Server, name: str, user: User | None = None) -> AccessKey:
    source = server.instances.get(container="amnezia-awg2").source
    return AccessKey.objects.create(
        source=source, name=name, public_key=name, user=user, status=KeyStatus.ACTIVE
    )


def test_a_rule_through_exits_keeps_their_order(page: Client, server: Server) -> None:
    first, second = socks_exit("Oslo"), socks_exit("Bergen")
    fields = {**DIRECT, "action": "exits", "on_failure": "next"}
    assert add(page, server, **fields, exit_1=second.pk, exit_2=first.pk) == []
    rule = CascadeRule.objects.get()
    assert [step.exit for step in rule.steps.all()] == [second, first]
    assert rule.to_core().exits == (second.pk, first.pk)
    assert AuditEvent.objects.filter(action="cascade.rule_add").exists()


def test_a_rule_for_networks_takes_shared_lists(page: Client, server: Server) -> None:
    kept = NetworkList.objects.create(kind=ListKind.COUNTRY, code="RU")
    fields = {
        "countries": "ru, KZ",
        "systems": "AS13335",
        "networks": "10.1.2.3/16\n1.1.1.1",
        "list_url": "https://lists.example/a.txt",
        "list_format": "cidr",
    }
    assert add(page, server, **CHOSEN, **fields) == []
    rule = CascadeRule.objects.get()
    assert not rule.everywhere
    assert sorted(rule.networks) == ["1.1.1.1/32", "10.1.0.0/16"]
    names = {str(item) for item in rule.lists.all()}
    assert names == {"RU", "KZ", "AS13335", "https://lists.example/a.txt"}
    assert kept in rule.lists.all()


@pytest.mark.parametrize(
    ("fields", "wrong"),
    [
        ({**CHOSEN}, "where"),
        ({**CHOSEN, "countries": "Russia"}, "countries"),
        ({**CHOSEN, "systems": "AS0"}, "systems"),
        ({**CHOSEN, "networks": "example.com"}, "networks"),
        ({**CHOSEN, "list_url": "file:///etc/passwd"}, "list_url"),
        ({**DIRECT, "audience": "keys"}, "keys"),
        ({**DIRECT, "audience": "plan"}, "plan"),
        ({**DIRECT, "action": "exits", "on_failure": "block"}, "exit_1"),
    ],
    ids=["nowhere", "country", "system", "network", "address", "keys", "plan", "exit"],
)
def test_a_wrong_rule_is_not_saved(
    page: Client, server: Server, fields: dict[str, str], wrong: str
) -> None:
    assert add(page, server, **fields) == [wrong]
    assert not CascadeRule.objects.exists()


def test_the_failure_policy_fits_the_number_of_exits(page: Client, server: Server) -> None:
    one, two = socks_exit("Oslo").pk, socks_exit("Bergen").pk
    fields = {**DIRECT, "action": "exits", "exit_1": one}
    assert add(page, server, **fields, on_failure="next") == ["on_failure"]
    assert add(page, server, **fields, on_failure="block", exit_2=two) == ["on_failure"]
    assert add(page, server, **fields, on_failure="next", exit_2=one) == ["exit_1"]


def test_exits_share_the_clients(page: Client, server: Server) -> None:
    one, two = socks_exit("Oslo").pk, socks_exit("Bergen").pk
    fields = {**DIRECT, "action": "exits", "exit_1": one, "balance": "on"}
    assert add(page, server, **fields, on_failure="block") == ["on_failure"]
    assert add(page, server, **fields, on_failure="next", exit_2=two) == ["on_failure"]
    assert add(page, server, **fields, on_failure="direct", exit_2=two) == []
    rule = CascadeRule.objects.get()
    assert rule.to_core().balance
    edit = reverse("cascade:rule-edit", args=[server.pk, rule.pk])
    assert page.get(edit).context["form"]["balance"].value() is True
    body = page.get(reverse("servers:detail", args=[server.pk])).content.decode()
    assert "Oslo / Bergen" in body


def test_an_exit_needs_its_service_peer_first(
    page: Client, server: Server, exit_server: ExitServer
) -> None:
    way = exit_server.exit()
    fields = {**DIRECT, "action": "exits", "on_failure": "block", "exit_1": way.pk}
    assert add(page, server, **fields) == ["exit_1"]


def test_a_server_is_not_its_own_exit(page: Client, server: Server) -> None:
    Exit.objects.create(name="Self", kind="managed", instance=server.instances.get())
    answer = page.get(reverse("cascade:rule-add", args=[server.pk]))
    assert not answer.context["form"].fields["exit_1"].queryset.exists()


def test_only_the_keys_of_the_server_are_offered(page: Client, server: Server) -> None:
    other = ServerFactory()
    instance_on(other, "amnezia-awg2", subnet="10.8.1.0/24")
    mine, foreign = key_on(server, "phone"), key_on(other, "tablet")
    assert add(page, server, **{**DIRECT, "audience": "keys"}, keys=[foreign.pk]) == ["keys"]
    assert add(page, server, **{**DIRECT, "audience": "keys"}, keys=[mine.pk]) == []
    assert list(CascadeRule.objects.get().keys.all()) == [mine]


def test_the_form_shows_the_rule_and_changes_it(page: Client, server: Server) -> None:
    plan = Plan.objects.create(name="Family")
    fields = {**CHOSEN, "audience": "plan", "plan": plan.pk, "countries": "RU"}
    url = "https://lists.example/a.txt"
    assert add(page, server, **fields, networks="10.1.0.0/16", list_url=url) == []
    rule = CascadeRule.objects.get()
    address = reverse("cascade:rule-edit", args=[server.pk, rule.pk])
    form = page.get(address).context["form"]
    assert form.shown == {"audience": "plan", "where": "chosen", "action": "direct"}
    assert (form["countries"].value(), form["networks"].value()) == ("RU", "10.1.0.0/16")
    assert form["lists"].value() == [NetworkList.objects.get(url=url).pk]

    page.post(address, {**DIRECT, "action": "block"})
    rule.refresh_from_db()
    assert (rule.audience, rule.plan, rule.action) == (RuleAudience.ALL, None, RuleAction.BLOCK)
    assert (rule.everywhere, rule.networks, rule.lists.count()) == (True, [], 0)
    assert not NetworkList.objects.filter(url=url).exists()


def test_a_wrong_choice_never_gets_into_the_script_of_the_page(
    page: Client, server: Server
) -> None:
    fields = {**DIRECT, "audience": "'};alert(1);//"}
    body = page.post(reverse("cascade:rule-add", args=[server.pk]), fields).content.decode()
    assert "audience: 'all'" in body
    assert "alert(1)" not in body.split("x-data=", 1)[1].split(">", 1)[0]


def test_rules_move_and_go(page: Client, server: Server) -> None:
    for action in ("direct", "block"):
        add(page, server, **{**DIRECT, "action": action})
    first, second = CascadeRule.objects.order_by("position")

    def press(name: str, rule: CascadeRule, **fields: str) -> list[CascadeRule]:
        page.post(reverse(f"cascade:rule-{name}", args=[server.pk, rule.pk]), fields)
        return list(CascadeRule.objects.order_by("position"))

    assert press("move", first, up="1") == [first, second]
    assert press("move", second, up="1") == [second, first]
    assert press("move", second) == [first, second]
    assert press("delete", first) == [second]
    actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"cascade.rule_move", "cascade.rule_delete"} <= actions


def test_the_card_lists_the_rules_and_a_list_not_taken_yet(page: Client, server: Server) -> None:
    add(page, server, **CHOSEN, countries="RU", networks="10.1.0.0/16")
    add(page, server, **{**DIRECT, "action": "block"})
    body = page.get(reverse("servers:detail", args=[server.pk])).content.decode()
    rules = body.split('id="cascade-rules"', 1)[1].split('id="cascade-exit-list"', 1)[0]
    assert "1. all clients · RU, 1 own network → <strong>straight out</strong>" in rules
    assert "2. all clients · all traffic → <strong>block</strong>" in rules
    assert "The list RU is not downloaded yet" in rules


def test_the_key_page_names_the_exit(page: Client, server: Server) -> None:
    user = UserFactory()
    plan = Plan.objects.create(name="Family")
    UserLimits.objects.update_or_create(user=user, defaults={"plan": plan})
    key = key_on(server, "phone", user)
    oslo = socks_exit("Oslo")

    def row(key: AccessKey) -> str:
        body = page.get(reverse("keys:detail", args=[key.pk])).content.decode()
        return body.split('id="key-exit"', 1)[1].split("</div>", 1)[0]

    assert "straight out" in row(key)
    add(page, server, **CHOSEN, networks="10.1.0.0/16")
    through = {"action": "exits", "on_failure": "block", "exit_1": oslo.pk}
    add(page, server, audience="plan", plan=plan.pk, where="all", **through)
    add(page, server, **{**DIRECT, "action": "block"})
    assert "Oslo" in row(key)
    assert "1 own network" in row(key)
    assert "the rest" not in row(key)
    assert "block" not in row(key).split("Oslo")[1]
    assert "Oslo" not in row(key_on(server, "tablet"))


def test_the_key_page_names_the_exit_given_by_sharing(page: Client, server: Server) -> None:
    key = key_on(server, "phone")
    AccessKey.objects.filter(pk=key.pk).update(client_ip="10.8.1.2")
    oslo, bergen = socks_exit("Oslo"), socks_exit("Bergen")
    exits = {"action": "exits", "exit_1": oslo.pk, "exit_2": bergen.pk, "balance": "on"}
    add(page, server, **{**DIRECT, **exits}, on_failure="block")

    def text() -> str:
        return page.get(reverse("keys:detail", args=[key.pk])).content.decode()

    assert "Oslo / Bergen" in text() and "(now" not in text()
    shares = {str(CascadeRule.objects.get().pk): {"amnezia-awg2 10.8.1.2": bergen.pk}}
    health = CascadeHealth(guard=True, shares=shares).to_dict()
    CascadeAgent.objects.filter(server=server).update(health=health)
    assert "(now Bergen)" in text()


def test_the_plan_page_links_its_rules(page: Client, server: Server) -> None:
    plan = Plan.objects.create(name="Family")
    address = reverse("plans:edit", args=[plan.pk])
    assert "plan-cascade" not in page.get(address).content.decode()
    add(page, server, **DIRECT)
    add(page, server, **{**DIRECT, "audience": "plan"}, plan=plan.pk)
    body = page.get(address).content.decode()
    rule = CascadeRule.objects.get(plan=plan)
    assert reverse("cascade:rule-edit", args=[server.pk, rule.pk]) in body
    assert f"{server.name}, rule 2" in body


def test_rules_need_the_cascade(client: Client, admin: User, server: Server) -> None:
    client.force_login(admin)
    assert client.get(reverse("cascade:rule-add", args=[server.pk])).status_code == 404


def test_a_client_sees_no_cascade_page(client: Client, server: Server) -> None:
    installed(server)
    rule = CascadeRule.objects.create(server=server, action=RuleAction.DIRECT)
    client.force_login(UserFactory())
    pages = [
        reverse("cascade:exits"),
        reverse("cascade:rule-add", args=[server.pk]),
        reverse("cascade:rule-edit", args=[server.pk, rule.pk]),
    ]
    assert {client.get(address).status_code for address in pages} == {403}
    delete = reverse("cascade:rule-delete", args=[server.pk, rule.pk])
    assert client.post(delete).status_code == 403
    assert CascadeRule.objects.exists()


def test_a_rule_for_domains_alone_keeps_them_checked(page: Client, server: Server) -> None:
    text = "Example.org.\n\n пример.рф\nexample.org"

    assert add(page, server, **CHOSEN, domains=text) == []

    rule = CascadeRule.objects.get()
    assert rule.domains == ["example.org", "xn--e1afmkfd.xn--p1ai"]
    core = rule.to_core()
    assert (core.domains, core.networks) == (True, False)
    edit = page.get(reverse("cascade:rule-edit", args=[server.pk, rule.pk]))
    assert edit.context["form"]["domains"].value() == "\n".join(rule.domains)
    card = page.get(reverse("servers:detail", args=[server.pk]))
    assert "2 " in card.content.decode()


@pytest.mark.parametrize(
    "line", ["https://example.org/a", "example", "a b.org", "x.org/#/0.0.0.0", "*.example.org"]
)
def test_a_line_that_is_no_domain_is_not_saved(page: Client, server: Server, line: str) -> None:
    assert add(page, server, **CHOSEN, domains=f"example.org\n{line}") == ["domains"]
    assert not CascadeRule.objects.exists()


def test_the_card_says_when_the_resolver_does_not_run(page: Client, server: Server) -> None:
    health = CascadeHealth(guard=True, resolver="missing")
    assert not health.works
    assert CascadeHealth.load(health.to_dict()) == health
    CascadeAgent.objects.filter(server=server).update(health=health.to_dict())

    card = page.get(reverse("servers:detail", args=[server.pk]))

    assert 'id="cascade-resolver"' in card.content.decode()
