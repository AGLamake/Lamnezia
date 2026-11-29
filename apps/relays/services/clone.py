"""The clone peers of a split group: the active keys of the group, as its members have them.

The panel writes them to the relay as a file of their own (docs/SPLIT.md 4.7), so issuing,
revoking or editing a key rewrites that file and not the agent config. They come from the
panel's keys and not from awg0.conf of the leader: a sync then needs no SSH to a member.
The monitor reads the files back from the relay, so the differences page tells the peers the
clone really lacks and the relay card the keys a missed write left out of it.
"""

import hashlib
import json
import logging
from collections.abc import Iterable, Iterator, Mapping

from django.utils.translation import gettext as _

from amnezia_core.awg import Peer
from amnezia_core.errors import AmneziaFormatError
from amnezia_core.relay import ClonePeers, clone_peers_file
from apps.groups.models import GroupMember, GroupRouting
from apps.keys.models import AccessKey, KeyStatus
from apps.keys.services.key_copies import KeyCopy, key_copies
from apps.keys.services.profile import ServerProfile
from apps.protocols.models import ProtocolInstance
from apps.relays.models import PeerRole
from apps.relays.services.container import FOLDER, NAME
from apps.ssh.errors import RemoteFileNotFoundError, SshError
from apps.ssh.services import RemoteHost

logger = logging.getLogger(__name__)


def clone_peers(leader: ProtocolInstance) -> ClonePeers:
    """The peers of the active keys of the group the instance leads, oldest first."""
    keys = (
        AccessKey.objects.filter(source=leader.source, status=KeyStatus.ACTIVE)
        .exclude(client_ip=None)
        .order_by("pk")
    )
    return ClonePeers(tuple(_peer(key, leader.preshared_key) for key in keys))


@key_copies.register
def split_clones() -> Iterator[KeyCopy]:
    """The leading server of each group an installed relay splits, with the clone it feeds and
    the peers the clone file on the relay held at the last reading."""
    leaders = (
        GroupMember.objects.filter(
            leading=True,
            group__routing=GroupRouting.SPLIT,
            group__relay__relay_role__installed_at__isnull=False,
            group__service_peers__role=PeerRole.UPLINK,
        )
        .select_related("group__relay__relay_role")
        .distinct()
    )
    for member in leaders:
        group = member.group
        name = _("the clone of group %(group)s on relay %(relay)s") % {
            "group": group.name,
            "relay": group.relay.name if group.relay else "",
        }
        held = group.relay.relay_role.clone_keys.get(str(group.port)) if group.relay else None
        keys = frozenset(held) if held is not None else None
        yield KeyCopy(ProtocolInstance.source_for(member.instance_id), name, keys)


def read_clone_keys(host: RemoteHost, ports: Iterable[int]) -> dict[str, list[str]]:
    """The public keys of the clone file of each port on the relay, over the connection open.

    A port without the file has an empty clone: the panel never wrote it there. A file that
    cannot be read or parsed is left out, and the copy stays unread for the differences page.
    """
    container = host.container(NAME)
    keys: dict[str, list[str]] = {}
    for port in sorted(ports):
        try:
            text = container.read_file(f"{FOLDER}/{clone_peers_file(port)}").decode("utf-8")
        except RemoteFileNotFoundError:
            text = ""
        except SshError as error:
            logger.warning("relay clone %s not read: %s", port, error.code)
            continue
        try:
            keys[str(port)] = sorted(ClonePeers.parse(text).public_keys)
        except (AmneziaFormatError, UnicodeDecodeError):
            logger.warning("relay clone %s not parsed", port)
    return keys


def peers_digest(files: Mapping[str, str]) -> str:
    """The digest of the files of the split groups of a relay, by file name: it changes with any
    key peer, network or own domain."""
    return hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()


def _peer(key: AccessKey, group_preshared_key: str) -> Peer:
    """The peer as WgKeys puts it on a member: the preshared key of its profile, if it has one."""
    preshared_key = (
        ServerProfile.from_json(key.profile).preshared_key if key.profile else group_preshared_key
    )
    return Peer(key.public_key, (f"{key.client_ip}/32",), preshared_key or None)
