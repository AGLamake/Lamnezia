"""Network lists shared by the split groups of the relays and the rules of the cascade.

A list is a country, an autonomous system, a list at an address, or own networks. The panel
downloads all but the last kind and keeps the last good networks of each.
"""

import re
from ipaddress import IPv4Network
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from amnezia_core.split_lists import SourceFormat, SplitListError
from apps.core.fields import LinkField, http_url

LIST_ERROR_LENGTH = 255
MAX_ASN = 2**32 - 1

# Aggregated IPv4 lists of the ipverse project, one network per line.
_COUNTRY_URL = (
    "https://raw.githubusercontent.com/ipverse/country-ip-blocks/master/country/{code}"
    "/ipv4-aggregated.txt"
)
_ASN_URL = (
    "https://raw.githubusercontent.com/ipverse/as-ip-blocks/master/as/{code}/ipv4-aggregated.txt"
)
# Delegations of the RIPE NCC: the addresses of Russia that split routing and the cascade take.
RIPE_DELEGATIONS_URL = "https://ftp.ripe.net/pub/stats/ripencc/delegated-ripencc-latest"
_COUNTRY = re.compile(r"[A-Z]{2}")
_ASN = re.compile(r"(?:AS)?([0-9]{1,10})")


class ListKind(models.TextChoices):
    COUNTRY = "country", _("country")
    ASN = "asn", _("autonomous system")
    URL = "url", _("list at an address")
    OWN = "own", _("own networks")


class ListFormat(models.TextChoices):
    """The format of a downloaded list (`amnezia_core.split_lists.SourceFormat`)."""

    CIDR = "cidr", _("networks, one per line")
    LIB4U = "lib4u", _("site list of the Amnezia application (JSON)")
    RIPE = "ripe", _("delegations of the RIPE NCC to Russia")


class ListFailure(models.TextChoices):
    """Why the last download was not taken; `NetworkList.error` holds the details."""

    DOWNLOAD = "download", _("The list did not download.")
    FORMAT = "format", _("The list does not read in its format.")
    SHRUNK = "shrunk", _("The list has less than half of the networks before.")


class NetworkList(models.Model):
    """A list of IPv4 networks. `full_clean` brings the code and the own networks to the form
    the rest of the panel expects."""

    kind = models.CharField(_("kind"), max_length=16, choices=ListKind)
    name = models.CharField(_("name"), max_length=100, blank=True, help_text=_("Of own networks."))
    # A country in capitals (RU) or the number of an autonomous system without "AS".
    code = models.CharField(_("country or AS number"), max_length=12, blank=True)
    url = LinkField(_("address"), max_length=500, blank=True, validators=[http_url])
    format = models.CharField(
        _("format"), max_length=16, choices=ListFormat, default=ListFormat.CIDR
    )
    networks = models.TextField(_("networks"), blank=True, help_text=_("One network per line."))
    size = models.PositiveIntegerField(_("networks in the list"), default=0)
    updated_at = models.DateTimeField(_("list taken at"), null=True, blank=True)
    checked_at = models.DateTimeField(_("checked at"), null=True, blank=True)
    failure = models.CharField(_("failure"), max_length=16, choices=ListFailure, blank=True)
    error = models.CharField(_("error"), max_length=LIST_ERROR_LENGTH, blank=True)
    created_at = models.DateTimeField(_("created"), auto_now_add=True)

    class Meta:
        verbose_name = _("network list")
        verbose_name_plural = _("network lists")
        ordering = ("pk",)
        constraints = (
            models.UniqueConstraint(
                fields=("url", "format"), condition=Q(kind="url"), name="network_list_url_once"
            ),
            models.UniqueConstraint(
                fields=("kind", "code"),
                condition=Q(kind__in=("country", "asn")),
                name="network_list_code_once",
            ),
            models.UniqueConstraint(
                fields=("name",), condition=Q(kind="own"), name="network_list_name_once"
            ),
        )

    def __str__(self) -> str:
        labels = {ListKind.COUNTRY: self.code, ListKind.ASN: f"AS{self.code}"}
        return labels.get(ListKind(self.kind)) or self.url or self.name

    @property
    def source_url(self) -> str:
        """Where the list is downloaded from; empty for own networks."""
        if self.kind == ListKind.COUNTRY:
            return _COUNTRY_URL.format(code=self.code.lower())
        if self.kind == ListKind.ASN:
            return _ASN_URL.format(code=self.code)
        return self.url

    @property
    def origin(self) -> str:
        """The list in a notification: the host of its address, or its code or name."""
        return urlsplit(self.url).hostname or str(self)

    @property
    def stored(self) -> list[IPv4Network]:
        """The networks the list has now; none before the first download."""
        return [IPv4Network(line) for line in self.networks.split()]

    def clean(self) -> None:
        if self.kind == ListKind.COUNTRY:
            self.code = self.code.strip().upper()
            if not _COUNTRY.fullmatch(self.code):
                raise ValidationError({"code": _("Enter a two-letter country code, such as RU.")})
        elif self.kind == ListKind.ASN:
            self.code = self._clean_asn()
        elif self.kind == ListKind.URL and not self.url:
            raise ValidationError({"url": _("Enter the address of the list.")})
        elif self.kind == ListKind.OWN:
            self._clean_own()

    def _clean_asn(self) -> str:
        found = _ASN.fullmatch(self.code.strip().upper())
        number = int(found[1]) if found else 0
        if not 0 < number <= MAX_ASN:
            message = _("Enter the number of an autonomous system, such as AS13335.")
            raise ValidationError({"code": message})
        return str(number)

    def _clean_own(self) -> None:
        if not self.name:
            raise ValidationError({"name": _("Name the list.")})
        try:
            networks = SourceFormat.CIDR.parse(self.networks)
        except SplitListError as error:
            message = _("Enter IPv4 networks, one per line.")
            raise ValidationError({"networks": message}) from error
        self.networks = networks_text(networks)
        self.size = len(networks)


def networks_text(networks: tuple[IPv4Network, ...]) -> str:
    """The networks as a list stores them, one per line."""
    return "".join(f"{network}\n" for network in networks)
