"""The parts of the agent's state file, as `amnezia_core.cascade_state` reads them."""

from typing import Any

from amnezia_core.cascade_exits import Exit
from amnezia_core.cascade_load import Slot
from amnezia_core.cascade_rule_nft import RuleData
from apps.cascade.agent.attachments import Attachment
from apps.cascade.agent.balancer import Shares
from apps.cascade.agent.checks import Watch


def entry_part(number: int, attachment: Attachment) -> dict[str, Any]:
    return {
        "number": number,
        "attached": attachment.since is not None,
        "attached_at": attachment.since,
        "error": attachment.error,
    }


def exit_part(way: Exit, watch: Watch, traffic: tuple[int, int]) -> dict[str, Any]:
    return {
        "number": way.number,
        "alive": watch.alive,
        "udp": watch.alive and watch.udp,
        "changed_at": watch.changed_at,
        "checked_at": watch.health.checked_at,
        "failures": watch.health.failures,
        "bytes_out": traffic[0],
        "bytes_in": traffic[1],
        "limiting": watch.limiting,
    }


def client_part(slot: Slot, traffic: tuple[int, int]) -> dict[str, Any]:
    client, way = slot
    return {
        "entry": client.entry,
        "address": str(client.address),
        "exit": way,
        "bytes_out": traffic[0],
        "bytes_in": traffic[1],
    }


def rule_part(number: int, data: RuleData, shares: Shares) -> dict[str, Any]:
    return {
        "number": number,
        "clients": len(data.clients or ()),
        "networks": len(data.networks),
        "addresses": len(data.addresses),
        "shares": [
            {"entry": client.entry, "address": str(client.address), "exit": way}
            for client, way in sorted(shares.items())
        ],
    }
