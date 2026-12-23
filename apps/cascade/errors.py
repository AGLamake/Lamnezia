"""Errors of installing, updating and removing the cascade agent, with a message and a hint."""

from enum import StrEnum

from django.utils.translation import gettext_lazy as _

from apps.ssh.errors import CatalogError, ErrorDescription


class CascadeErrorCode(StrEnum):
    NOT_INSTALLED = "cascade_not_installed"
    NOT_REMOVED = "cascade_not_removed"
    NO_SYSTEMD = "cascade_no_systemd"
    OLD_KERNEL = "cascade_old_kernel"
    NO_TUN = "cascade_no_tun"
    NO_NFT = "cascade_no_nft"
    FOREIGN_CONTAINERS = "cascade_foreign_containers"
    BAD_CONFIG = "cascade_bad_config"
    EXIT_TAKEN = "cascade_exit_taken"
    EXIT_IN_USE = "cascade_exit_in_use"
    EXIT_REMOVED = "cascade_exit_removed"
    EXIT_SUBNET = "cascade_exit_subnet"
    WARP_NO_CURL = "cascade_warp_no_curl"
    WARP_UNREACHABLE = "cascade_warp_unreachable"
    WARP_REFUSED = "cascade_warp_refused"
    WARP_ANSWER = "cascade_warp_answer"
    WARP_REST_TAKEN = "cascade_warp_rest_taken"
    WARP_NO_RULES = "cascade_warp_no_rules"


CASCADE_ERRORS: dict[CascadeErrorCode, ErrorDescription] = {
    CascadeErrorCode.NOT_INSTALLED: ErrorDescription(
        _("The cascade agent is not on the server."),
        _("Install the cascade on the server card again."),
    ),
    CascadeErrorCode.NOT_REMOVED: ErrorDescription(
        _("The container of the cascade agent is still on the server."),
        _("See the step log; remove it with `docker rm -f lamnezia-cascade` and try again."),
    ),
    CascadeErrorCode.NO_SYSTEMD: ErrorDescription(
        _("The server has no systemd."),
        _(
            "The leak guard of the cascade is loaded by systemd before Docker: without it the "
            "clients would go out with the address of the server after a reboot. Use a server "
            "with systemd."
        ),
    ),
    CascadeErrorCode.OLD_KERNEL: ErrorDescription(
        _("The kernel of the server is too old for the cascade."),
        _("Linux 5.10 or newer is needed. Update the system and reboot the server."),
    ),
    CascadeErrorCode.NO_TUN: ErrorDescription(
        _("The server has no /dev/net/tun."),
        _("Turn on TUN/TAP in the control panel of the hosting provider and try again."),
    ),
    CascadeErrorCode.NO_NFT: ErrorDescription(
        _("nftables could not be installed on the server."),
        _("See the step log; install the package `nftables` by hand and try again."),
    ),
    CascadeErrorCode.FOREIGN_CONTAINERS: ErrorDescription(
        _("Other containers on the server share the Docker networks the cascade closes."),
        _(
            "While the cascade agent is down, they cannot open new connections to the outside. "
            "The server card lists them: confirm there to install the cascade all the same."
        ),
    ),
    CascadeErrorCode.BAD_CONFIG: ErrorDescription(
        _("The settings of the cascade cannot be written to the server."),
        _("A protocol, an exit or a rule of the server has a value the agent does not take."),
    ),
    CascadeErrorCode.EXIT_TAKEN: ErrorDescription(
        _("This server cannot be made an exit."),
        _(
            "An exit needs AmneziaWG or WireGuard on another server of the panel, outside of "
            "groups and not an exit already. Reload the page and choose again."
        ),
    ),
    CascadeErrorCode.EXIT_IN_USE: ErrorDescription(
        _("A rule of the cascade uses the exit."),
        _("Take the exit out of the rules first."),
    ),
    CascadeErrorCode.EXIT_REMOVED: ErrorDescription(
        _("The protocol of the exit is removed from its server."),
        _("Restore the protocol on the card of that server, then try again."),
    ),
    CascadeErrorCode.EXIT_SUBNET: ErrorDescription(
        _("The exit server has another client subnet than the panel knows."),
        _("Import the protocol of that server again, then try again."),
    ),
    CascadeErrorCode.WARP_NO_CURL: ErrorDescription(
        _("curl could not be installed on the server."),
        _("See the step log; install the package `curl` by hand and try again."),
    ),
    CascadeErrorCode.WARP_UNREACHABLE: ErrorDescription(
        _("The server cannot reach Cloudflare to register in WARP."),
        _(
            "The provider may block api.cloudflareclient.com. Try again later, or make a WARP "
            "config for WireGuard elsewhere and import it as an exit."
        ),
    ),
    CascadeErrorCode.WARP_REFUSED: ErrorDescription(
        _("Cloudflare refused the registration in WARP."),
        _("See the step log for the code. After many attempts wait an hour and try again."),
    ),
    CascadeErrorCode.WARP_ANSWER: ErrorDescription(
        _("Cloudflare answered the registration in WARP in an unknown way."),
        _("Try again later. If it repeats, Cloudflare has changed the service: update the panel."),
    ),
    CascadeErrorCode.WARP_REST_TAKEN: ErrorDescription(
        _("Another rule takes all remaining traffic already."),
        _("Delete or narrow the rule for all clients and all traffic, then try again."),
    ),
    CascadeErrorCode.WARP_NO_RULES: ErrorDescription(
        _("No rule of the server can take WARP as a spare exit."),
        _(
            "That needs a rule through other exits, with fewer than five of them and without "
            "sharing the clients. Add one, then try again."
        ),
    ),
}


class CascadeError(CatalogError[CascadeErrorCode]):
    """The cascade agent cannot be installed, updated or removed."""

    catalog = CASCADE_ERRORS
