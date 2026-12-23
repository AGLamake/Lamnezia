import json
from datetime import UTC, datetime
from ipaddress import IPv4Address
from typing import Any

import pytest

from amnezia_core.cascade_files import Client
from amnezia_core.cascade_state import (
    CascadeState,
    EntryState,
    ExitState,
    Limiting,
    RuleState,
)
from amnezia_core.errors import CascadeFormatError

NOW = 1798000000
MOMENT = datetime.fromtimestamp(NOW, UTC)


def state() -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": NOW,
        "guard": True,
        "error": "",
        "entries": [
            {"number": 1, "attached": True, "attached_at": NOW, "error": ""},
            {"number": 2, "attached": False, "attached_at": None, "error": "no container"},
        ],
        "exits": [
            {
                "number": 7,
                "alive": False,
                "udp": False,
                "changed_at": NOW,
                "checked_at": None,
                "failures": 3,
                "bytes_out": 10,
                "bytes_in": 20,
            }
        ],
        "rules": [{"number": 3, "clients": 2, "networks": 9000, "addresses": 0}],
    }


def test_reads_what_the_agent_wrote() -> None:
    assert CascadeState.parse(json.dumps(state())) == CascadeState(
        updated_at=MOMENT,
        guard=True,
        error="",
        entries=(
            EntryState(1, True, MOMENT, ""),
            EntryState(2, False, None, "no container"),
        ),
        exits=(ExitState(7, False, False, MOMENT, None, 3, 10, 20),),
        rules=(RuleState(3, 2, 9000, 0),),
    )


def test_reads_the_limit_and_the_shares() -> None:
    data = state()
    data["exits"][0]["limiting"] = "policed"
    data["rules"][0]["shares"] = [{"entry": 1, "address": "10.8.1.2", "exit": 7}]
    read = CascadeState.parse(json.dumps(data))

    assert read.exits[0].limiting is Limiting.POLICED
    assert read.rules[0].shares == ((Client(1, IPv4Address("10.8.1.2")), 7),)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda data: data.update(version=2),
        lambda data: data.update(updated_at=None),
        lambda data: data.pop("guard"),
        lambda data: data.update(exits={}),
        lambda data: data["exits"][0].update(alive=1),
        lambda data: data["exits"][0].update(bytes_in=-1),
        lambda data: data["entries"][0].update(error=None),
        lambda data: data["rules"][0].update(networks=True),
        lambda data: data["exits"][0].update(limiting="half"),
        lambda data: data["rules"][0].update(shares=[{"entry": 1, "address": "x", "exit": 7}]),
    ],
)
def test_rejects_a_spoiled_file(spoil: Any) -> None:
    data = state()
    spoil(data)

    with pytest.raises(CascadeFormatError):
        CascadeState.parse(json.dumps(data))
