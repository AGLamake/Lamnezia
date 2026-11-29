"""A pair of AWG and VLESS keys issued in one action."""

from collections.abc import Iterator
from contextlib import AbstractContextManager

import pytest
from django.test import Client
from django.urls import reverse

from amnezia_core.containers import AWG2, WIREGUARD, WgContainer
from amnezia_core.xray import XRAY, XrayContainer
from apps.accounts.tests.factories import UserFactory
from apps.core.models import SiteSettings
from apps.core.services.site_settings import cached_settings
from apps.keys.models import AccessKey
from apps.keys.services.instances import Instance, instances
from apps.keys.services.pair import ProtocolPair
from apps.keys.tests.conftest import HOST, SOURCE
from apps.ssh.services import RemoteHost

pytestmark = pytest.mark.django_db

XRAY_SOURCE = "xray:1"
WG_SOURCE = "wg:1"


def unreachable() -> AbstractContextManager[RemoteHost]:
    raise AssertionError("the form and the issue reach no server")


def instance(source: str, container: WgContainer | XrayContainer = AWG2) -> Instance:
    return Instance(source, source, HOST, unreachable, container)


@pytest.fixture
def both() -> Iterator[None]:
    """An AWG, an XRay and a plain WireGuard instance."""

    def provider() -> list[Instance]:
        return [
            instance(SOURCE),
            instance(XRAY_SOURCE, container=XRAY),
            instance(WG_SOURCE, container=WIREGUARD),
        ]

    instances.register(provider)
    yield
    instances.unregister(provider)


@pytest.fixture
def awg_only() -> Iterator[None]:
    def provider() -> list[Instance]:
        return [instance(SOURCE)]

    instances.register(provider)
    yield
    instances.unregister(provider)


def issue_form(client: Client) -> object:
    return client.get(reverse("keys:issue")).context["form"]


@pytest.mark.usefixtures("both")
class TestProtocolPair:
    def test_awg_pairs_with_xray_only(self) -> None:
        pair = ProtocolPair([SOURCE, XRAY_SOURCE, WG_SOURCE])

        assert pair.pairs(SOURCE, XRAY_SOURCE)
        assert pair.pairs(XRAY_SOURCE, SOURCE)
        assert not pair.pairs(SOURCE, SOURCE)
        assert not pair.pairs(WG_SOURCE, XRAY_SOURCE)
        assert pair.partner(SOURCE) == XRAY_SOURCE
        assert pair.partner(WG_SOURCE) is None

    def test_no_pair_without_both_protocols(self) -> None:
        assert ProtocolPair([SOURCE, XRAY_SOURCE]).possible
        assert not ProtocolPair([SOURCE, WG_SOURCE]).possible


@pytest.mark.usefixtures("both")
class TestIssuePair:
    def test_one_action_issues_both_keys(self, admin_client: Client) -> None:
        owner = UserFactory()

        response = admin_client.post(
            reverse("keys:issue"),
            {"user": owner.pk, "source": SOURCE, "second_source": XRAY_SOURCE, "name": "phone"},
        )

        assert response.status_code == 302
        keys = AccessKey.objects.filter(user=owner, name="phone")
        assert sorted(keys.values_list("source", flat=True)) == [SOURCE, XRAY_SOURCE]

    def test_two_keys_of_one_family_are_refused(self, admin_client: Client) -> None:
        owner = UserFactory()

        response = admin_client.post(
            reverse("keys:issue"),
            {"user": owner.pk, "source": SOURCE, "second_source": SOURCE, "name": "phone"},
        )

        assert response.status_code == 200
        assert response.context["form"].errors["second_source"]
        assert not AccessKey.objects.filter(user=owner).exists()

    def test_the_pair_is_offered_when_the_settings_say_so(self, admin_client: Client) -> None:
        assert issue_form(admin_client).fields["second_source"].initial is None  # type: ignore[attr-defined]
        site = SiteSettings.load()
        site.second_protocol = True
        site.save()
        cached_settings.invalidate()

        form = issue_form(admin_client)

        assert form.fields["second_source"].initial == XRAY_SOURCE  # type: ignore[attr-defined]
        assert dict(form.fields["second_source"].choices) == {  # type: ignore[attr-defined]
            "": "None",
            SOURCE: SOURCE,
            XRAY_SOURCE: XRAY_SOURCE,
        }


@pytest.mark.usefixtures("awg_only")
def test_without_xray_there_is_no_second_protocol(admin_client: Client) -> None:
    assert "second_source" not in issue_form(admin_client).fields  # type: ignore[attr-defined]
