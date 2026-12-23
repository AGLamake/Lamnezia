"""Kinds of the network lists: their codes, addresses and own networks."""

import pytest
from django.core.exceptions import ValidationError

from apps.netlists.models import ListKind, NetworkList

pytestmark = pytest.mark.django_db


def cleaned(kind: ListKind, **fields: str) -> NetworkList:
    found = NetworkList(kind=kind, **fields)
    found.full_clean()
    return found


def test_a_country_is_downloaded_by_its_code() -> None:
    found = cleaned(ListKind.COUNTRY, code=" ru ")

    assert (found.code, str(found), found.origin) == ("RU", "RU", "RU")
    assert found.source_url.endswith("/country/ru/ipv4-aggregated.txt")


@pytest.mark.parametrize("typed", ["AS13335", "as13335", "13335", "0013335"])
def test_an_autonomous_system_is_downloaded_by_its_number(typed: str) -> None:
    found = cleaned(ListKind.ASN, code=typed)

    assert (found.code, str(found)) == ("13335", "AS13335")
    assert found.source_url.endswith("/as/13335/ipv4-aggregated.txt")


def test_own_networks_are_stored_merged() -> None:
    found = cleaned(ListKind.OWN, name="office", networks="10.0.0.0/25\n10.0.0.128/25 # b\n")

    assert (found.networks, found.size) == ("10.0.0.0/24\n", 1)
    assert [str(network) for network in found.stored] == ["10.0.0.0/24"]
    assert found.source_url == ""


@pytest.mark.parametrize(
    ("kind", "fields", "wrong"),
    [
        (ListKind.COUNTRY, {"code": "../x"}, "code"),
        (ListKind.COUNTRY, {"code": "RUS"}, "code"),
        (ListKind.ASN, {"code": "0"}, "code"),
        (ListKind.ASN, {"code": "4294967296"}, "code"),
        (ListKind.ASN, {"code": "13335/x"}, "code"),
        (ListKind.URL, {}, "url"),
        (ListKind.URL, {"url": "ftp://lists.example/ru.txt"}, "url"),
        (ListKind.OWN, {"networks": "10.0.0.0/8"}, "name"),
        (ListKind.OWN, {"name": "office", "networks": "office"}, "networks"),
        (ListKind.OWN, {"name": "office"}, "networks"),
    ],
)
def test_a_wrong_list_is_refused(kind: ListKind, fields: dict[str, str], wrong: str) -> None:
    with pytest.raises(ValidationError) as caught:
        cleaned(kind, **fields)

    assert wrong in caught.value.message_dict


def test_a_country_is_kept_once() -> None:
    cleaned(ListKind.COUNTRY, code="RU").save()

    with pytest.raises(ValidationError):
        cleaned(ListKind.COUNTRY, code="ru")
