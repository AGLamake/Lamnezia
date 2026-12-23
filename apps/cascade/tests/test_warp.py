"""Cloudflare WARP as an exit: the registration through the server, the modes and the removal."""

import json
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from django.test import Client
from django.urls import reverse

from amnezia_core.cascade import Action, OnFailure
from amnezia_core.cascade_exits import AwgExit
from amnezia_core.keys import KeyPair
from apps.accounts.models import User
from apps.cascade.errors import CascadeError, CascadeErrorCode
from apps.cascade.models import CascadeRule, Exit, ExitKind, FailurePolicy, RuleAction
from apps.cascade.services.config import CascadePlan
from apps.cascade.services.exits import remove_exit
from apps.cascade.services.warp import WARP_KIND, start_renewal, start_setup
from apps.cascade.services.warp_rules import WarpMode
from apps.cascade.tests.conftest import instance_on, socks_exit
from apps.cascade.tests.exit_case import installed
from apps.cascade.tests.test_config import through
from apps.cascade.tests.test_views import card
from apps.operations.models import Operation, OperationStatus
from apps.operations.tests.secrets import secrets_written
from apps.protocols.tests.awg_case import Start
from apps.servers.models import Server
from apps.servers.tests.factories import ServerFactory
from apps.ssh.errors import ErrorCode, SshError
from apps.ssh.services import CommandResult

pytestmark = pytest.mark.django_db

CLOUDFLARE_KEY = KeyPair.generate().public_key


class FakeCloudflare:
    """A server whose curl is answered by a WARP in memory."""

    def __init__(self) -> None:
        self.devices: dict[str, str] = {}
        self.requests: list[str] = []
        self.scripts: list[str] = []
        self.down = False
        self.curl = True
        self.curl_exit = 0
        self.refusal = ""
        self.answer = ""
        self.locked = 0

    @contextmanager
    def connect(self, server: Server) -> Iterator["FakeCloudflare"]:
        if self.down:
            raise SshError(ErrorCode.HOST_UNREACHABLE, server.host)
        yield self

    @contextmanager
    def lock(self) -> Iterator[None]:
        self.locked += 1
        yield

    def sh(self, script: str, *, stdin: bytes = b"", timeout: float | None = None) -> CommandResult:
        self.scripts.append(script)
        if script.startswith("command -v curl"):
            return _result(0 if self.curl else 1)
        if "apt-get" in script:
            self.curl = True
            return _result(0)
        assert self.locked
        request = stdin.decode()
        self.requests.append(request)
        if self.curl_exit:
            return _result(self.curl_exit)
        if self.refusal:
            return _result(0, f'{{"errors": [{{"code": 1015}}]}}\n{self.refusal}')
        return _result(0, self._remove(request) if "DELETE" in request else self._register())

    def _register(self) -> str:
        number = len(self.requests)
        device, token = f"device-{number}", f"secret-token-{number}"
        self.devices[device] = token
        endpoint = {"v4": "162.159.192.10:0", "host": "engage.cloudflareclient.com:2408"}
        config = {
            "peers": [{"public_key": CLOUDFLARE_KEY, "endpoint": endpoint}],
            "interface": {"addresses": {"v4": "172.16.0.2"}},
        }
        answer = json.dumps({"id": device, "token": token, "config": config})
        return f"{self.answer or answer}\n200"

    def _remove(self, request: str) -> str:
        device = next(name for name in self.devices if f"/reg/{name}" in request)
        assert f"Bearer {self.devices.pop(device)}" in request
        return "\n204"


def _result(code: int, output: str = "") -> CommandResult:
    return CommandResult(code, output.encode(), b"")


@pytest.fixture
def cloudflare(monkeypatch: pytest.MonkeyPatch) -> FakeCloudflare:
    fake = FakeCloudflare()
    monkeypatch.setattr("apps.cascade.services.warp.connect", fake.connect)
    return fake


class WarpCase:
    """A server with the cascade and the operations on its WARP."""

    def __init__(self, server: Server, admin: User, start: Start) -> None:
        self.server = server
        self._agent = installed(server)
        self._admin = admin
        self._start = start

    def set_up(self, mode: WarpMode = WarpMode.ADD) -> Operation:
        return self._start(lambda: start_setup(self._agent, mode, user=self._admin))

    def renew(self, way: Exit) -> Operation:
        return self._start(lambda: start_renewal(way, user=self._admin))

    def remove(self, way: Exit) -> Operation:
        def launch() -> Operation:
            operation = remove_exit(self.server, way, user=self._admin)
            assert operation is not None
            return operation

        return self._start(launch)


@pytest.fixture
def warp(server: Server, cloudflare: FakeCloudflare, admin: User, start: Start) -> WarpCase:
    return WarpCase(server, admin, start)


def log_of(operation: Operation) -> str:
    return "\n".join(operation.steps.values_list("log", flat=True))


def test_warp_becomes_an_exit_of_the_server(
    warp: WarpCase, server: Server, cloudflare: FakeCloudflare
) -> None:
    operation = warp.set_up()

    assert operation.status == OperationStatus.SUCCEEDED
    way = Exit.objects.get()
    assert (way.kind, way.server, way.name) == (ExitKind.WARP, server, f"WARP {server.name}")
    core = way.to_core_for(server.pk).way
    assert isinstance(core, AwgExit)
    assert (str(core.endpoint), str(core.address)) == ("162.159.192.10:2408", "172.16.0.2/32")
    assert (core.server_public_key, dict(core.awg_params), core.mtu) == (CLOUDFLARE_KEY, {}, 1280)
    assert not CascadeRule.objects.exists()
    for secret in ("secret-token-1", core.private_key):
        assert not secrets_written(operation, secret)
        assert secret not in "".join(cloudflare.scripts)
    assert core.private_key not in cloudflare.requests[0]
    assert "secret-token-1" not in CascadePlan.of(server).config.to_json()


def test_curl_is_installed_when_the_server_has_none(
    warp: WarpCase, cloudflare: FakeCloudflare
) -> None:
    cloudflare.curl = False

    assert warp.set_up().status == OperationStatus.SUCCEEDED
    assert any("apt-get" in script and "curl" in script for script in cloudflare.scripts)


@pytest.mark.parametrize(
    ("fault", "code", "logged"),
    [
        ({"curl_exit": 28}, CascadeErrorCode.WARP_UNREACHABLE, "exit 28"),
        ({"refusal": "429"}, CascadeErrorCode.WARP_REFUSED, "HTTP 429, code 1015"),
        ({"answer": '{"token": "leaked"}'}, CascadeErrorCode.WARP_ANSWER, "KeyError"),
        ({"answer": "leaked"}, CascadeErrorCode.WARP_ANSWER, "JSONDecodeError"),
    ],
)
def test_a_failed_registration_adds_nothing(
    warp: WarpCase,
    cloudflare: FakeCloudflare,
    fault: dict[str, int | str],
    code: CascadeErrorCode,
    logged: str,
) -> None:
    vars(cloudflare).update(fault)

    operation = warp.set_up(WarpMode.ALL)

    assert (operation.status, operation.error_code) == (OperationStatus.FAILED, code)
    assert logged in log_of(operation)
    assert not secrets_written(operation, "leaked")
    assert not Exit.objects.exists()
    assert not CascadeRule.objects.exists()


def test_all_traffic_goes_first_and_the_rest_last_by_one_rule(
    warp: WarpCase, server: Server, cloudflare: FakeCloudflare
) -> None:
    other = through(
        server, socks_exit("Oslo"), position=1, everywhere=False, networks=["1.1.1.0/24"]
    )

    warp.set_up(WarpMode.ALL)

    first, second = CascadeRule.objects.order_by("position")
    assert second == other
    way = Exit.objects.get(kind=ExitKind.WARP)
    core = first.to_core()
    assert (core.exits, core.on_failure, core.everywhere) == ((way.pk,), OnFailure.BLOCK, True)

    warp.set_up(WarpMode.REST)
    warp.set_up(WarpMode.REST)

    assert list(CascadeRule.objects.order_by("position")) == [other, first]
    assert len(cloudflare.requests) == 1


def test_warp_never_lets_its_traffic_straight_out(warp: WarpCase, server: Server) -> None:
    warp.set_up(WarpMode.ALL)
    CascadeRule.objects.update(on_failure=FailurePolicy.DIRECT)

    warp.set_up(WarpMode.ALL)

    assert CascadeRule.objects.get().on_failure == FailurePolicy.BLOCK


@pytest.mark.parametrize("action", [RuleAction.DIRECT, RuleAction.BLOCK])
def test_the_rest_is_refused_when_a_rule_takes_it(
    warp: WarpCase, server: Server, cloudflare: FakeCloudflare, action: str
) -> None:
    CascadeRule.objects.create(server=server, action=action, everywhere=True)

    with pytest.raises(CascadeError) as caught:
        warp.set_up(WarpMode.REST)

    assert caught.value.code == CascadeErrorCode.WARP_REST_TAKEN
    assert not cloudflare.requests


def test_a_spare_exit_comes_after_the_others_and_before_the_block(
    warp: WarpCase, server: Server
) -> None:
    oslo, paris = socks_exit("Oslo"), socks_exit("Paris")
    straight = through(server, oslo, position=1, on_failure=FailurePolicy.DIRECT)
    shared = through(server, oslo, paris, position=2, balance=True)
    full = through(server, *(socks_exit(str(number)) for number in range(5)), position=3)

    operation = warp.set_up(WarpMode.SPARE)
    warp.set_up(WarpMode.SPARE)

    way = Exit.objects.get(kind=ExitKind.WARP)
    straight.refresh_from_db()
    core = straight.to_core()
    assert (core.exits, core.on_failure) == ((oslo.pk, way.pk), OnFailure.NEXT)
    assert (shared.steps.count(), full.steps.count()) == (2, 5)
    assert log_of(operation).count("is left as it is") == 2


def test_a_spare_exit_moves_the_rule_for_all_traffic_below_the_others(
    warp: WarpCase, server: Server
) -> None:
    other = through(server, socks_exit("Oslo"), position=1)
    warp.set_up(WarpMode.ALL)
    own = CascadeRule.objects.exclude(pk=other.pk).get()

    warp.set_up(WarpMode.SPARE)

    assert list(CascadeRule.objects.order_by("position")) == [other, own]


def test_a_spare_exit_needs_a_rule_through_other_exits(warp: WarpCase, server: Server) -> None:
    CascadeRule.objects.create(server=server, action=Action.BLOCK.value)

    with pytest.raises(CascadeError) as caught:
        warp.set_up(WarpMode.SPARE)

    assert caught.value.code == CascadeErrorCode.WARP_NO_RULES


def test_another_registration_keeps_the_exit_and_its_rules(
    warp: WarpCase, cloudflare: FakeCloudflare
) -> None:
    warp.set_up(WarpMode.ALL)
    before = Exit.objects.get()

    operation = warp.renew(before)

    assert operation.status == OperationStatus.SUCCEEDED
    after = Exit.objects.get()
    assert after.pk == before.pk and after.settings != before.settings
    assert CascadeRule.objects.get().steps.get().exit == after
    assert list(cloudflare.devices) == ["device-2"]


def test_a_failed_renewal_keeps_the_old_registration(
    warp: WarpCase, cloudflare: FakeCloudflare
) -> None:
    warp.set_up()
    before = Exit.objects.get()
    cloudflare.refusal = "500"

    warp.renew(before)

    assert Exit.objects.get().settings == before.settings


def test_warp_is_removed_with_its_registration_unless_a_rule_uses_it(
    warp: WarpCase, server: Server, cloudflare: FakeCloudflare
) -> None:
    warp.set_up(WarpMode.ALL)
    way = Exit.objects.get()
    with pytest.raises(CascadeError) as caught:
        warp.remove(way)
    assert caught.value.code == CascadeErrorCode.EXIT_IN_USE
    CascadeRule.objects.all().delete()

    operation = warp.remove(way)

    assert operation.status == OperationStatus.SUCCEEDED
    assert not Exit.objects.exists()
    assert not cloudflare.devices
    assert not secrets_written(operation, "secret-token-1")


@pytest.mark.parametrize(("field", "value"), [("down", True), ("refusal", "404")])
def test_warp_leaves_the_panel_even_if_cloudflare_is_not_told(
    warp: WarpCase,
    cloudflare: FakeCloudflare,
    field: str,
    value: object,
) -> None:
    warp.set_up()
    way = Exit.objects.get()
    setattr(cloudflare, field, value)

    operation = warp.remove(way)

    assert operation.status == OperationStatus.SUCCEEDED
    assert not Exit.objects.exists()


def test_a_deleted_server_takes_its_warp_and_rules_along(warp: WarpCase, server: Server) -> None:
    warp.set_up(WarpMode.ALL)
    oslo = socks_exit("Oslo")

    server.delete()

    assert list(Exit.objects.all()) == [oslo]
    assert not CascadeRule.objects.exists()


def test_warp_is_not_for_other_servers(
    warp: WarpCase, server: Server, client: Client, admin: User
) -> None:
    warp.set_up()
    way = Exit.objects.get()
    other: Server = ServerFactory()
    instance_on(other, "amnezia-awg2", subnet="10.8.2.0/24")
    installed(other)
    client.force_login(admin)

    assert way.name in client.get(reverse("cascade:rule-add", args=[server.pk])).content.decode()
    assert way.name not in client.get(reverse("cascade:rule-add", args=[other.pk])).content.decode()
    assert "Register again" not in card(client, other)
    through(other, way)
    with pytest.raises(CascadeError) as caught:
        CascadePlan.of(other)
    assert caught.value.code == CascadeErrorCode.BAD_CONFIG


def test_the_card_installs_warp_and_then_offers_its_modes(
    server: Server, client: Client, admin: User, cloudflare: FakeCloudflare, start: Start
) -> None:
    installed(server)
    client.force_login(admin)
    text = card(client, server)
    assert "Install WARP" in text and 'value="add"' in text

    def press() -> Operation:
        client.post(reverse("cascade:warp", args=[server.pk]), {"mode": "all"})
        return Operation.objects.get(kind=WARP_KIND)

    assert start(press).status == OperationStatus.SUCCEEDED
    text = card(client, server)
    assert "Install WARP" not in text and 'value="add"' not in text
    assert "Register again" in text
    assert "secret-token-1" not in text


def test_an_unknown_mode_and_a_missing_warp_are_not_found(
    server: Server, client: Client, admin: User
) -> None:
    installed(server)
    client.force_login(admin)

    wrong = client.post(reverse("cascade:warp", args=[server.pk]), {"mode": "x"})
    missing = client.post(reverse("cascade:warp-renew", args=[server.pk]))

    assert (wrong.status_code, missing.status_code) == (404, 404)
    assert not Operation.objects.exists()
