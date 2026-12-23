"""The exits on the cascade card: making, importing, placing and removing them, and who may."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import reverse

from amnezia_core.cascade_exits import Endpoint, SocksExit
from amnezia_core.keys import KeyPair
from amnezia_core.vpn_link import encode_vpn_link
from apps.accounts.models import Role, User
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.cascade.forms import MAX_CONFIG_SIZE
from apps.cascade.models import Exit, ExitKind, ExitPeer
from apps.cascade.services.exits import PLACE_KIND, REMOVE_EXIT_KIND
from apps.cascade.tests.conftest import socks_exit
from apps.cascade.tests.exit_case import ExitServer, installed
from apps.cascade.tests.test_config import through
from apps.cascade.tests.test_views import card
from apps.operations.models import Operation
from apps.servers.models import Server

pytestmark = pytest.mark.django_db

KEYS = KeyPair.generate()
CONFIG = f"""[Interface]
PrivateKey = {KEYS.private_key}
Address = 10.0.0.2/32

[Peer]
PublicKey = {KeyPair.generate().public_key}
AllowedIPs = 0.0.0.0/0
Endpoint = 198.51.100.9:51820
"""


@pytest.fixture
def signed(client: Client, admin: User, server: Server) -> Client:
    """An administrator; the server has the cascade."""
    installed(server)
    client.force_login(admin)
    return client


def imported(client: Client, server: Server, **fields: object) -> str:
    """The page after the import form was sent."""
    url = reverse("cascade:exit-import", args=[server.pk])
    return client.post(url, {"name": "Paris", **fields}, follow=True).content.decode()


def test_the_card_offers_the_other_servers_and_makes_one_an_exit(
    signed: Client, server: Server, exit_server: ExitServer
) -> None:
    text = card(signed, server)
    assert f'<option value="{exit_server.instance.pk}">' in text
    assert "There are no exits yet." in text

    response = signed.post(
        reverse("cascade:exit-add", args=[server.pk]), {"instance": exit_server.instance.pk}
    )

    operation = Operation.objects.get(kind=PLACE_KIND)
    assert response["Location"] == reverse("operations:detail", args=[operation.pk])
    text = card(signed, server)
    assert "exit_instance" not in text
    assert "no service peer for this server yet" in text


@pytest.mark.parametrize("chosen", ["", "x", "²", "999999"])
def test_a_wrong_choice_makes_no_exit(signed: Client, server: Server, chosen: str) -> None:
    signed.post(reverse("cascade:exit-add", args=[server.pk]), {"instance": chosen})

    assert not Exit.objects.exists()


def test_a_config_is_imported_from_text_a_link_and_a_file(signed: Client, server: Server) -> None:
    awg = {"last_config": f'{{"config": {_quoted(CONFIG)}}}'}
    link = encode_vpn_link(
        {"hostName": "198.51.100.9", "containers": [{"container": "amnezia-awg2", "awg": awg}]}
    )
    imported(signed, server, name="text", config=CONFIG)
    imported(signed, server, name="link", config=link)
    imported(signed, server, name="file", upload=SimpleUploadedFile("a.conf", CONFIG.encode()))

    ways = Exit.objects.order_by("pk")
    assert [way.name for way in ways] == ["text", "link", "file"]
    assert {(way.kind, way.address) for way in ways} == {
        (ExitKind.AWG_CONFIG, "198.51.100.9:51820")
    }
    assert len({way.settings for way in ways}) == 1
    assert ways[0].to_core().number == ways[0].pk
    event = AuditEvent.objects.filter(action="cascade.exit_import").first()
    assert event is not None and KEYS.private_key not in str(event.data)
    assert KEYS.private_key not in card(signed, server)


def _quoted(text: str) -> str:
    return '"' + text.replace("\n", "\\n") + '"'


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({}, "one of the two"),
        ({"config": CONFIG, "upload": b"x"}, "one of the two"),
        ({"config": CONFIG.replace("PublicKey", "Other")}, "The line PublicKey has no valid key."),
        ({"config": CONFIG.replace(":51820", "")}, "The line Endpoint needs"),
        ({"config": "vpn://%%%"}, "link is damaged"),
        ({"upload": b"\xff\xfe"}, "not a client config"),
        ({"upload": b"x" * (MAX_CONFIG_SIZE + 1)}, "too large"),
        ({"config": CONFIG, "name": "taken"}, "this name already"),
    ],
    ids=range(8),
)
def test_a_bad_import_tells_why_without_the_key(
    signed: Client, server: Server, fields: dict[str, object], message: str
) -> None:
    socks_exit("taken")
    if isinstance(upload := fields.get("upload"), bytes):
        fields = {**fields, "upload": SimpleUploadedFile("a.conf", upload)}

    page = imported(signed, server, **fields)

    assert message in page
    assert KEYS.private_key not in page
    assert Exit.objects.count() == 1


def test_an_imported_exit_is_removed_at_once(signed: Client, server: Server) -> None:
    way = socks_exit("Paris")
    rule = through(server, way)
    url = reverse("cascade:exit-remove", args=[server.pk, way.pk])

    assert "A rule of the cascade uses the exit." in signed.post(url, follow=True).content.decode()
    rule.delete()
    assert "is removed" in signed.post(url, follow=True).content.decode()

    assert not Exit.objects.exists()
    assert not Operation.objects.exists()
    assert AuditEvent.objects.filter(action=REMOVE_EXIT_KIND).count() == 1


def test_a_managed_exit_has_buttons_for_its_peer_and_its_removal(
    signed: Client, server: Server, exit_server: ExitServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    way = exit_server.exit()
    ExitPeer.objects.create(
        exit=way, agent=server.cascade_agent, private_key="x", public_key="y", host_number=7
    )
    text = card(signed, server)
    assert "Put the peer again" in text
    assert "10.8.1.7" in text
    assert "Remove from the panel only" not in text

    monkeypatch.setattr(Server, "online", False)
    assert "Remove from the panel only" in card(signed, server)

    signed.post(reverse("cascade:exit-place", args=[server.pk, way.pk]))
    signed.post(reverse("cascade:exit-remove", args=[server.pk, way.pk]), {"forget": "1"})
    assert Operation.objects.filter(kind=PLACE_KIND).exists()
    assert Operation.objects.get(kind=REMOVE_EXIT_KIND).params["forget"] is True


def test_a_peer_needs_the_cascade_on_the_server(
    client: Client, admin: User, server: Server, exit_server: ExitServer
) -> None:
    client.force_login(admin)

    client.post(reverse("cascade:exit-place", args=[server.pk, exit_server.exit().pk]))

    assert not Operation.objects.exists()


PROXY = {"name": "Oslo", "host": "proxy.example.com", "port": "1080"}


def added(client: Client, server: Server, **fields: str) -> str:
    """The page after the proxy form was sent."""
    url = reverse("cascade:exit-proxy", args=[server.pk])
    return client.post(url, PROXY | fields, follow=True).content.decode()


def test_a_proxy_is_saved_with_its_login_encrypted(signed: Client, server: Server) -> None:
    page = added(signed, server, username="lisa", password=" pa ss ")

    way = Exit.objects.get()
    assert (way.kind, way.address) == (ExitKind.SOCKS5, "proxy.example.com:1080")
    assert way.to_core().way == SocksExit(Endpoint("proxy.example.com", 1080), "lisa", " pa ss ")
    with connection.cursor() as cursor:
        cursor.execute("SELECT settings FROM cascade_exit")
        assert "pa ss" not in cursor.fetchone()[0]
    event = AuditEvent.objects.get(action="cascade.exit_proxy")
    assert not any(secret in f"{event.data} {page}" for secret in ("lisa", "pa ss"))


def test_a_proxy_may_be_open(signed: Client, server: Server) -> None:
    added(signed, server)

    assert Exit.objects.get().to_core().way == SocksExit(Endpoint("proxy.example.com", 1080))


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"name": "taken"}, "this name already"),
        ({"host": "socks5://proxy"}, "must be an IPv4 address or a domain name"),
        ({"host": "2001:db8::1"}, "must be an IPv4 address or a domain name"),
        ({"port": "70000"}, "65535"),
        ({"username": "lisa"}, "or neither"),
        ({"password": "s3cr3t"}, "or neither"),
        ({"username": "lisa", "password": "s3cr3t" + "я" * 200}, "too long"),
    ],
)
def test_a_bad_proxy_tells_why_without_the_password(
    signed: Client, server: Server, fields: dict[str, str], message: str
) -> None:
    socks_exit("taken")

    page = added(signed, server, **fields)

    assert message in page
    assert "s3cr3t" not in page
    assert Exit.objects.count() == 1


@pytest.mark.parametrize(
    "name", ["exit-add", "exit-import", "exit-proxy", "exit-place", "exit-remove"]
)
def test_a_server_owner_does_not_touch_the_exits(client: Client, server: Server, name: str) -> None:
    owner = UserFactory(role=Role.OWNER)
    server.moderators.add(owner)
    client.force_login(owner)
    way = socks_exit("Paris")
    numbers = [server.pk, way.pk] if name in {"exit-place", "exit-remove"} else [server.pk]

    response = client.post(
        reverse(f"cascade:{name}", args=numbers), PROXY | {"name": "Mine", "config": CONFIG}
    )

    assert response.status_code in {403, 404}
    assert Exit.objects.count() == 1


def test_the_protocol_of_an_exit_is_neither_removed_nor_joined(
    signed: Client, exit_server: ExitServer
) -> None:
    exit_server.exit()
    url = reverse("protocols:remove", args=[exit_server.instance.pk])

    page = signed.post(url, {"server_name": exit_server.instance.server.name}, follow=True)

    assert "is the exit “Frankfurt” of the cascade" in page.content.decode()
    assert not Operation.objects.exists()
