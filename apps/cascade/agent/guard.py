"""The leak guard: nftables of the host that close the bridges of the Amnezia containers.

The routing of `links` dies with the network namespace of its container. Until the agent has
attached the new one, its clients would go out with the address of the server. So a connection
from these bridges to the outside passes only from the ports of the containers without cascade,
which the agent lists. A service of the host loads the same rules before Docker with no ports:
after a boot everything waits for the agent.

A port is the name of a veth on the bridge, new at every start of a container. An address would
not do: Docker gives the address of a removed neighbour to the next container.

The set of the ports is declared with `typeof`: with a set declared by `type` in the nftables of
the agent, 1.1, every command of the older nft of the host crashes (1.0.6 of Debian 12).
"""

import subprocess
from collections.abc import Collection, Iterable

from apps.cascade.agent.netns import HOST_PID, Namespace, Veth

TABLE = "lamnezia_cascade_guard"
# The default Docker network and the one of AmneziaDNS; either may have the default route.
BRIDGES = ("docker0", "amn0")
_PASS = 0x40000000


def ruleset(ports: Collection[str] = ()) -> str:
    """Both tables for one `nft -f`; it replaces them at once, with no moment without rules."""
    bridges = ", ".join(f'"{name}"' for name in BRIDGES)
    names = ", ".join(f'"{name}"' for name in sorted(ports))
    elements = f" elements = {{ {names} }};" if ports else ""
    return f"""\
table bridge {TABLE}
delete table bridge {TABLE}
table inet {TABLE}
delete table inet {TABLE}
table bridge {TABLE} {{
	set ports {{ typeof iifname;{elements} }}
	chain prerouting {{
		type filter hook prerouting priority -300; policy accept;
		iifname @ports meta mark set meta mark or {_PASS:#x}
	}}
}}
table inet {TABLE} {{
	chain forward {{
		type filter hook forward priority -10; policy accept;
		iifname != {{ {bridges} }} accept
		oifname {{ {bridges} }} accept
		ct direction reply ct status dnat counter accept
		meta mark and {_PASS:#x} != 0 meta mark set meta mark and {~_PASS & 0xFFFFFFFF:#x} accept
		counter drop
	}}
}}
"""


class Guard:
    """Keeps the rules on the host with the ports that pass."""

    def __init__(self, host: Namespace | None = None) -> None:
        self._host = host or Namespace(HOST_PID)
        self._ports: frozenset[str] | None = None

    def keep(self, ports: frozenset[str]) -> None:
        """Load the rules when the ports changed or something else removed the tables.

        The first call always loads them: those of the boot may be of an older version.
        """
        if ports != self._ports or not self._loaded():
            self._host.load(ruleset(ports))
            self._ports = ports

    def ports(self, containers: Iterable[Namespace]) -> frozenset[str]:
        """The ports of these containers on the closed bridges.

        Both ends must name each other: an index alone repeats between namespaces.
        """
        ends = {(veth.peer, veth.index) for each in containers for veth in _veths(each)}
        return frozenset(
            veth.name
            for veth in self._host.veths()
            if veth.bridge in BRIDGES and (veth.index, veth.peer) in ends
        )

    def _loaded(self) -> bool:
        chains = (("bridge", "prerouting"), ("inet", "forward"))
        return all(
            self._host.ok("nft", "list", "chain", family, TABLE, chain) for family, chain in chains
        )


def _veths(container: Namespace) -> tuple[Veth, ...]:
    """Nothing for a container that has just stopped: its port closes."""
    try:
        return container.veths()
    except subprocess.CalledProcessError:
        return ()
