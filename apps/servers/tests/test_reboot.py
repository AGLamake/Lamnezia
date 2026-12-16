"""The button that reboots a server and waits for its containers."""

from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Role
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditEvent
from apps.operations.models import Operation, OperationStatus
from apps.relocation.services import panel_machine
from apps.servers.models import Server
from apps.servers.services.reboot import REBOOT_KIND, RebootErrorCode
from apps.servers.tests.factories import ServerFactory
from apps.servers.tests.fake_reboot import FakeRebootServer

pytestmark = pytest.mark.django_db

PANEL_ADDRESS = "203.0.113.200"


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def surroundings(monkeypatch: pytest.MonkeyPatch, settings: Any, tmp_path: Path) -> Path:
    monkeypatch.setattr("apps.operations.services.waiting.time", FakeTime())
    monkeypatch.setattr(panel_machine, "resolve", lambda name: set())
    settings.SITE_URL = f"https://{PANEL_ADDRESS}"
    boot_id = tmp_path / "boot_id"
    boot_id.write_text("panel-boot\n")
    monkeypatch.setattr("apps.servers.services.reboot.LOCAL_BOOT_ID", boot_id)
    return boot_id


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeRebootServer:
    fake = FakeRebootServer()
    monkeypatch.setattr("apps.servers.services.reboot.connect", fake.connect)
    return fake


@pytest.fixture
def server() -> Server:
    return ServerFactory(host="203.0.113.10")


@pytest.fixture
def browser(client: Client) -> Client:
    client.force_login(UserFactory(role=Role.ADMIN))
    return client


def press(client: Client, server: Server, capture: Any) -> Any:
    with capture(execute=True):
        return client.post(reverse("servers:reboot", args=[server.pk]))


def operation() -> Operation:
    return Operation.objects.get(kind=REBOOT_KIND)


def test_the_reboot_waits_for_the_server_and_its_containers(
    browser: Client,
    server: Server,
    fake: FakeRebootServer,
    django_capture_on_commit_callbacks: Any,
) -> None:
    response = press(browser, server, django_capture_on_commit_callbacks)

    assert response.url == reverse("operations:detail", args=[operation().pk])
    assert operation().status == OperationStatus.SUCCEEDED, operation().error_message
    assert fake.reboots == 1
    assert AuditEvent.objects.filter(action=REBOOT_KIND).exists()


@pytest.mark.parametrize(
    ("breaks", "code"),
    [
        ({"down": 10_000}, RebootErrorCode.NOT_BACK),
        ({"lost": ["lamnezia-relay"]}, RebootErrorCode.CONTAINERS_DOWN),
    ],
    ids=["server does not come back", "a container does not start"],
)
def test_a_reboot_that_did_not_recover_fails(  # noqa: PLR0913, PLR0917
    browser: Client,
    server: Server,
    fake: FakeRebootServer,
    django_capture_on_commit_callbacks: Any,
    breaks: dict[str, Any],
    code: RebootErrorCode,
) -> None:
    for name, value in breaks.items():
        setattr(fake, name, value)

    press(browser, server, django_capture_on_commit_callbacks)

    assert operation().status == OperationStatus.FAILED
    assert operation().error_code == code


def test_the_operation_refuses_the_machine_it_runs_on(
    browser: Client,
    server: Server,
    fake: FakeRebootServer,
    surroundings: Path,
    django_capture_on_commit_callbacks: Any,
) -> None:
    surroundings.write_text(f"{fake.boot_id}\n")

    press(browser, server, django_capture_on_commit_callbacks)

    assert operation().error_code == RebootErrorCode.PANEL_MACHINE
    assert fake.reboots == 0


def test_the_panel_machine_gets_a_hint_instead_of_the_button(browser: Client) -> None:
    server = ServerFactory(host=PANEL_ADDRESS)

    page = browser.get(reverse("servers:detail", args=[server.pk])).content.decode()
    response = browser.post(reverse("servers:reboot", args=[server.pk]))

    assert reverse("servers:reboot", args=[server.pk]) not in page
    assert 'id="reboot-panel-machine"' in page
    assert response["Location"] == reverse("servers:detail", args=[server.pk])
    assert not Operation.objects.exists()


def test_another_server_has_the_button(browser: Client, server: Server) -> None:
    page = browser.get(reverse("servers:detail", args=[server.pk])).content.decode()

    assert reverse("servers:reboot", args=[server.pk]) in page


def test_a_second_press_opens_the_running_reboot(browser: Client, server: Server) -> None:
    first = browser.post(reverse("servers:reboot", args=[server.pk]))
    second = browser.post(reverse("servers:reboot", args=[server.pk]))

    assert first["Location"] == second["Location"]
    assert Operation.objects.count() == 1


def test_a_moderator_cannot_reboot(client: Client, server: Server) -> None:
    client.force_login(UserFactory(role=Role.MODERATOR))

    response = client.post(reverse("servers:reboot", args=[server.pk]))

    assert response.status_code == 403
    assert not Operation.objects.exists()
