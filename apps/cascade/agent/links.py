"""The link between the agent and a container of an entry: a veth pair and the routing to it.

Inside the container the agent adds only its interface, a routing table and `ip rule` lines for
the packets of the clients. They live as long as the network namespace of the container: a
container started again has none of them.
"""

from ipaddress import IPv4Network

from amnezia_core.cascade import Entry
from amnezia_core.cascade_nft import entry_route
from apps.cascade.agent.netns import Namespace

# The end of the pair inside the container.
INNER = "lcx0"
TABLE = "7100"
# AmneziaDNS answers the clients from its own Docker network, past the agent.
DNS_NETWORK = IPv4Network("172.29.172.0/24")

# While the agent changes the rest, the first rule holds the packets of the clients; the last
# one holds them when the table has no route: the link is gone with its agent.
_HOLD, _DNS, _CLIENTS, _REST = 7098, 7099, 7100, 7101
_LINK_PREFIX = 30


class Links:
    """Attaches the containers of the entries to the agent and releases them."""

    def __init__(self, own: Namespace | None = None) -> None:
        self._own = own or Namespace()

    def attached(self, entry: Entry, pid: int) -> bool:
        """Whether the packets of the clients in this very container go to the agent."""
        inside = Namespace(pid)
        source = (str(entry.subnet), entry.interface)
        wanted = {(preference, *source) for preference in (_DNS, _CLIENTS, _REST)}
        return (
            _rules(inside) == wanted
            and _leads(inside, TABLE, str(entry.agent_address), INNER)
            and _leads(
                self._own, entry_route(entry).split()[-1], str(entry.container_address), entry.link
            )
        )

    def attach(self, entry: Entry, pid: int) -> None:
        """Lead the clients of the container to the agent, whatever was there before.

        At no moment do their packets take another way. CalledProcessError when a command fails:
        the packets stay held.
        """
        inside = Namespace(pid)
        clients = ("from", str(entry.subnet), "iif", entry.interface)
        if not any(preference == _HOLD for preference, *_source in _rules(inside)):
            _add_rule(inside, _HOLD, *clients, "unreachable")
        _drop_rules(inside, _DNS, _CLIENTS, _REST)
        self._connect(entry, inside)
        _add_rule(inside, _REST, *clients, "unreachable")
        _add_rule(inside, _CLIENTS, *clients, "lookup", TABLE)
        _add_rule(inside, _DNS, *clients, "to", str(DNS_NETWORK), "lookup", "main")
        _drop_rules(inside, _HOLD)

    def release(self, pid: int) -> bool:
        """Give the clients of a container their own way back; False if it was not attached."""
        inside = Namespace(pid)
        if not _rules(inside):
            return False
        inside.ok("ip", "link", "del", INNER)
        _drop_rules(inside, _HOLD, _DNS, _CLIENTS, _REST)
        return True

    def _connect(self, entry: Entry, inside: Namespace) -> None:
        own = self._own
        # Either end takes the whole pair with it.
        own.ok("ip", "link", "del", entry.link)
        inside.ok("ip", "link", "del", INNER)
        own.run(
            "ip", "link", "add", entry.link, "type", "veth",
            "peer", "name", INNER, "netns", str(inside.pid),
        )  # fmt: skip
        ends = (
            (own, entry.link, entry.agent_address),
            (inside, INNER, entry.container_address),
        )
        for namespace, link, address in ends:
            namespace.run("ip", "address", "add", f"{address}/{_LINK_PREFIX}", "dev", link)
            namespace.run("ip", "link", "set", link, "up")
        own.run("ip", *entry_route(entry).split())
        inside.run(
            "ip", "route", "replace", "default", "via", str(entry.agent_address),
            "dev", INNER, "table", TABLE,
        )  # fmt: skip


def _add_rule(namespace: Namespace, preference: int, *rule: str) -> None:
    namespace.run("ip", "rule", "add", "pref", str(preference), *rule)


def _drop_rules(namespace: Namespace, *preferences: int) -> None:
    for preference in preferences:
        while namespace.ok("ip", "rule", "del", "pref", str(preference)):
            pass


def _rules(namespace: Namespace) -> set[tuple[int, str, str]]:
    """The rules of the agent in a container: the preference, the clients, their interface."""
    return {
        (rule["priority"], f"{rule.get('src')}/{rule.get('srclen', 32)}", rule.get("iif", ""))
        for rule in namespace.read("ip", "-j", "rule", "show")
        if rule["priority"] in (_HOLD, _DNS, _CLIENTS, _REST)
    }


def _leads(namespace: Namespace, table: str, gateway: str, link: str) -> bool:
    """Whether a route of the table goes through the gateway on a link that is up."""
    return any(
        (route.get("gateway"), route.get("dev")) == (gateway, link)
        and "linkdown" not in route.get("flags", ())
        for route in namespace.read("ip", "-j", "route", "show", "table", table)
    )
