"""Keys of a group behind its relay: their address, the DNS check and whose traffic is whose."""

import json
import socket
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.groups import tasks
from apps.groups.errors import GroupError
from apps.groups.models import GroupMember, ServerGroup
from apps.groups.services.addressing import (
    DomainAnswers,
    DomainCheck,
    GroupKeyAddress,
    client_host,
    client_hosts,
    key_sources,
)
from apps.groups.services.membership import create_group, update_group
from apps.groups.tasks import check_group_domain
from apps.groups.tests.conftest import JOINER_HOST, LEADER_HOST, PORT, Run, succeeded
from apps.keys.models import AccessKey
from apps.keys.services.issued import IssuedKeys
from apps.notifications.events import Event
from apps.notifications.models import Notification
from apps.protocols.models import ProtocolInstance
from apps.protocols.providers import key_instances, traffic_targets
from apps.protocols.services.readdress import ServerReaddress
from apps.protocols.tests.awg_case import issued_key
from apps.relays.models import Relay
from apps.servers.models import Server
from apps.servers.services.address_load import AddressLoad
from apps.servers.tests.factories import ServerFactory
from apps.support.services.context import keys_seen
from apps.traffic.models import TrafficCounter

pytestmark = pytest.mark.django_db

RELAY_HOST = "203.0.113.30"
DOMAIN = "vpn.example.com"


@pytest.fixture
def relay_server() -> Server:
    return ServerFactory(host=RELAY_HOST)


@pytest.fixture
def browser(client: Client, admin: User) -> Client:
    client.force_login(admin)
    return client


def install(server: Server) -> None:
    Relay.objects.update_or_create(server=server, defaults={"installed_at": timezone.now()})


def behind(group: ServerGroup, relay: Server, domain: str = "") -> ServerGroup:
    group.relay, group.domain = relay, domain
    group.save(update_fields=["relay", "domain"])
    return group


def endpoint(key: AccessKey) -> tuple[str, int]:
    key.refresh_from_db()
    profile = json.loads(key.profile)
    return profile["host"], profile["port"]


def host_of_keys(source: str) -> str:
    return next(instance.host for instance in key_instances() if instance.source == source)


def test_keys_go_to_the_leading_server_until_the_relay_is_installed(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    behind(group, relay_server, DOMAIN)
    assert client_host(group) is None

    Relay.objects.create(server=relay_server)
    assert client_host(group) is None
    assert host_of_keys(leader.source) == LEADER_HOST


def test_keys_of_a_relayed_group_carry_its_domain_or_the_relay_address(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    install(relay_server)
    behind(group, relay_server)
    assert client_hosts() == {leader.source: RELAY_HOST}

    behind(group, relay_server, DOMAIN)
    assert client_host(group) == DOMAIN
    assert host_of_keys(leader.source) == DOMAIN


def test_the_load_of_the_relay_address_counts_its_groups(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    issued_key(leader, UserFactory())
    behind(group, relay_server)
    assert AddressLoad(relay_server, timezone.now()).active_keys() == 0

    install(relay_server)

    assert AddressLoad(relay_server, timezone.now()).active_keys() == 1
    assert AddressLoad(leader.server, timezone.now()).active_keys() == 0


def test_earlier_keys_move_to_the_relay_and_owners_are_told_once(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    owner = UserFactory()
    first, second = issued_key(leader, owner), issued_key(leader, owner)
    install(relay_server)
    behind(group, relay_server, DOMAIN)

    assert GroupKeyAddress(group).apply() == 2

    assert endpoint(first) == endpoint(second) == (DOMAIN, PORT)
    notification = Notification.objects.get(event=Event.KEYS_UPDATED)
    assert (notification.user, notification.data["server"]) == (owner, leader.server.name)
    assert GroupKeyAddress(group).outdated == []


def test_imported_keys_without_a_profile_stay_as_they_are(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    key = issued_key(leader, UserFactory())
    imported = AccessKey.objects.create(
        user=UserFactory(), source=leader.source, public_key="imported", imported=True
    )
    install(relay_server)
    behind(group, relay_server)

    assert GroupKeyAddress(group).apply() == 1

    assert endpoint(key) == (RELAY_HOST, PORT)
    imported.refresh_from_db()
    assert imported.profile == ""


def test_new_group_behind_a_running_relay_moves_the_keys_of_its_leader(
    leader: ProtocolInstance, relay_server: Server, admin: User
) -> None:
    key = issued_key(leader, UserFactory())
    install(relay_server)

    create_group(ServerGroup(name="Europe", relay=relay_server), leader, actor=admin)

    assert endpoint(key) == (RELAY_HOST, PORT)


def test_a_new_domain_takes_the_keys_at_once(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server, admin: User
) -> None:
    install(relay_server)
    behind(group, relay_server)
    owner = UserFactory()
    key = issued_key(leader, owner)
    GroupKeyAddress(group).apply()
    Notification.objects.all().delete()

    group.domain = DOMAIN
    assert update_group(group, actor=admin) == 1

    assert endpoint(key) == (DOMAIN, PORT)
    assert Notification.objects.get(event=Event.KEYS_UPDATED).user == owner


def test_keys_go_back_to_the_leading_server_without_the_relay(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server, admin: User
) -> None:
    install(relay_server)
    behind(group, relay_server, DOMAIN)
    key = issued_key(leader, UserFactory())
    GroupKeyAddress(group).apply()

    group.relay = None
    update_group(group, actor=admin)

    assert endpoint(key) == (LEADER_HOST, PORT)


def test_keys_wait_for_another_relay_to_run_the_group(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server, admin: User
) -> None:
    install(relay_server)
    behind(group, relay_server)
    key = issued_key(leader, UserFactory())
    GroupKeyAddress(group).apply()
    other = ServerFactory(host="203.0.113.40")
    install(other)

    group.relay = other
    assert update_group(group, actor=admin) == 0

    assert endpoint(key) == (RELAY_HOST, PORT)


def test_a_member_server_cannot_be_the_relay(
    group: ServerGroup, leader: ProtocolInstance, admin: User
) -> None:
    group.relay = leader.server

    with pytest.raises(GroupError):
        update_group(group, actor=admin)

    group.refresh_from_db()
    assert group.relay is None


def test_a_key_issued_while_the_relay_starts_takes_its_address(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    key = issued_key(leader, UserFactory())
    install(relay_server)
    behind(group, relay_server)

    IssuedKeys([key]).save()

    assert endpoint(key) == (RELAY_HOST, PORT)


def test_traffic_of_a_member_counts_for_the_keys_of_the_leader(
    leader: ProtocolInstance, joiner: ProtocolInstance, join: Run
) -> None:
    assert key_sources() == {}  # a joining server does not run the group identity yet

    succeeded(join())

    assert key_sources() == {joiner.source: leader.source}
    by_name = {target.name: target for target in traffic_targets()}
    assert by_name[joiner.server.name].key_sources == {joiner.source: leader.source}
    assert by_name[leader.server.name].key_sources == {}


def test_a_group_key_is_seen_on_any_member(
    group: ServerGroup, leader: ProtocolInstance, joiner: ProtocolInstance
) -> None:
    GroupMember.objects.create(group=group, instance=joiner, priority=1)
    owner = UserFactory()
    key = issued_key(leader, owner)
    seen = timezone.now()
    TrafficCounter.objects.create(
        source=joiner.source,
        key_source=leader.source,
        public_key=key.public_key,
        latest_handshake=seen,
        collected_at=seen,
    )

    assert [entry.seen for entry in keys_seen(owner)] == [seen]


class TestDomainCheck:
    @staticmethod
    def warnings(group: ServerGroup, ipv4: dict[str, list[str]], ipv6: list[str]) -> list[str]:
        def resolve(name: str) -> list[str]:
            if name not in ipv4:
                raise OSError(name)
            return ipv4[name]

        DomainCheck(group, resolve, lambda _name: ipv6).run()
        return DomainCheck(group).warnings()

    def test_nothing_shows_before_the_check(self, group: ServerGroup, relay_server: Server) -> None:
        behind(group, relay_server, DOMAIN)

        assert DomainCheck(group).answers() is None
        assert DomainCheck(group).warnings() == []

    def test_page_asks_no_dns_and_queues_the_check(
        self,
        group: ServerGroup,
        relay_server: Server,
        browser: Client,
        monkeypatch: pytest.MonkeyPatch,
        django_capture_on_commit_callbacks: Any,
    ) -> None:
        behind(group, relay_server, DOMAIN)
        queued: list[int] = []

        def getaddrinfo(*_args: Any) -> list[tuple[Any, ...]]:
            raise AssertionError("the page asked DNS")

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(tasks.check_group_domain, "delay", queued.append)

        with django_capture_on_commit_callbacks(execute=True):
            response = browser.get(reverse("groups:detail", args=[group.pk]))

        assert response.status_code == 200
        assert queued == [group.pk]
        assert f"{DOMAIN} is being checked" in response.content.decode()

    def test_page_shows_the_cached_warnings(
        self, group: ServerGroup, relay_server: Server, browser: Client
    ) -> None:
        behind(group, relay_server, DOMAIN)
        self.warnings(group, {RELAY_HOST: [RELAY_HOST]}, [])

        page = browser.get(reverse("groups:detail", args=[group.pk])).content.decode()

        assert "does not resolve" in page
        assert "is being checked" not in page

    def test_another_domain_is_checked_anew(self, group: ServerGroup, relay_server: Server) -> None:
        behind(group, relay_server, DOMAIN)
        self.warnings(group, {RELAY_HOST: [RELAY_HOST]}, [])

        group.domain = "other.example.com"

        assert DomainCheck(group).answers() is None

    def test_the_task_caches_the_answers(
        self, group: ServerGroup, relay_server: Server, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        behind(group, relay_server, DOMAIN)

        def getaddrinfo(_name: str, _port: None, family: int) -> list[tuple[Any, ...]]:
            if family == socket.AF_INET6:
                raise socket.gaierror("no AAAA")
            return [(family, 0, 0, "", (RELAY_HOST, 0))]

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

        check_group_domain(group.pk)

        assert DomainCheck(group).answers() == DomainAnswers([RELAY_HOST], [RELAY_HOST], [])

    def test_domain_with_the_relay_address_only_is_fine(
        self, group: ServerGroup, relay_server: Server
    ) -> None:
        behind(group, relay_server, DOMAIN)

        assert self.warnings(group, {DOMAIN: [RELAY_HOST], RELAY_HOST: [RELAY_HOST]}, []) == []

    def test_domain_that_does_not_resolve(self, group: ServerGroup, relay_server: Server) -> None:
        behind(group, relay_server, DOMAIN)

        [warning] = self.warnings(group, {RELAY_HOST: [RELAY_HOST]}, [])
        assert "does not resolve" in warning

    def test_domain_pointing_elsewhere_and_with_an_aaaa_record(
        self, group: ServerGroup, relay_server: Server
    ) -> None:
        behind(group, relay_server, DOMAIN)

        other, aaaa = self.warnings(
            group, {DOMAIN: [JOINER_HOST], RELAY_HOST: [RELAY_HOST]}, ["2001:db8::1"]
        )
        assert JOINER_HOST in other
        assert "AAAA" in aaaa

    def test_no_domain_nothing_to_check(self, group: ServerGroup, relay_server: Server) -> None:
        behind(group, relay_server)

        assert self.warnings(group, {}, [LEADER_HOST]) == []


def test_a_new_address_of_the_leading_server_leaves_the_keys_on_the_relay(
    group: ServerGroup, leader: ProtocolInstance, relay_server: Server
) -> None:
    key = issued_key(leader, UserFactory())
    install(relay_server)
    behind(group, relay_server, DOMAIN)
    GroupKeyAddress(group).apply()
    Server.objects.filter(pk=leader.server_id).update(host="198.51.100.77")

    readdress = ServerReaddress(Server.objects.get(pk=leader.server_id))
    readdress.apply(UserFactory(), reissue=False)

    assert readdress.outdated == []
    assert endpoint(key) == (DOMAIN, PORT)
