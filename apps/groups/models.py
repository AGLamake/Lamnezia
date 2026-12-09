"""Server groups: AmneziaWG servers that are clones of one leader behind a relay.

docs/FALLBACK.md section 4. A protocol instance is either standalone or a member of one group:
the one-to-one link of `GroupMember` makes the modes exclusive.
"""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class GroupProtocol(models.TextChoices):
    AWG3 = "awg3", _("AmneziaWG 3.1")


class GroupRouting(models.TextChoices):
    """How the relay carries the group (docs/SPLIT.md): forwards the port or splits the traffic."""

    FORWARD = "forward", _("forward")
    SPLIT = "split", _("split")


class GroupListMode(models.TextChoices):
    """What the network list of a split group holds (`amnezia_core.split_lists.ListMode`)."""

    EXCLUDE = "exclude", _("blacklist: abroad all but the list")
    INCLUDE = "include", _("whitelist: abroad only the list")


class QuarantineMode(models.TextChoices):
    """What the panel does with a member server blocked from Russia (services/quarantine.py)."""

    OFF = "off", _("off")
    KEYS = "keys", _("move the keys only")
    STOP = "stop", _("move the keys and stop the protocols")


class ServerGroup(models.Model):
    """Servers with one identity: the server key, [Interface], subnet, port and peers of the leader.

    Clients reach the group through the relay on `port`, by `domain` or the relay address.
    """

    name = models.CharField(_("name"), max_length=100, unique=True)
    protocol = models.CharField(
        _("protocol"), max_length=16, choices=GroupProtocol, default=GroupProtocol.AWG3
    )
    port = models.PositiveIntegerField(_("port"))
    domain = models.CharField(
        _("domain"),
        max_length=253,
        blank=True,
        help_text=_("Host name whose A record points to the relay; keys of the group use it."),
    )
    relay = models.ForeignKey(
        "servers.Server",
        verbose_name=_("relay"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="relayed_groups",
    )
    routing = models.CharField(
        _("routing"), max_length=16, choices=GroupRouting, default=GroupRouting.FORWARD
    )
    list_mode = models.CharField(
        _("list mode"), max_length=16, choices=GroupListMode, default=GroupListMode.EXCLUDE
    )
    dns_all = models.BooleanField(
        _("answer all DNS"),
        default=False,
        help_text=_(
            "The relay's resolver answers every DNS query of the clients on port 53, whatever "
            "server a device asks."
        ),
    )
    quarantine = models.CharField(
        _("quarantine of a blocked server"),
        max_length=16,
        choices=QuarantineMode,
        default=QuarantineMode.OFF,
        help_text=_(
            "When the probe points find a member blocked from Russia, the relay moves the "
            "clients to a live member and skips the blocked one for the days below. Stopping "
            "the protocols stops every protocol of that server but the leading one of a group."
        ),
    )
    quarantine_days = models.PositiveSmallIntegerField(
        _("days of quarantine"),
        default=7,
        validators=[MinValueValidator(1), MaxValueValidator(90)],
        help_text=_(
            "Then the panel checks the server from Russia: reachable, it comes back; still "
            "blocked, the quarantine goes on as long again."
        ),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("server group")
        verbose_name_plural = _("server groups")
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    @property
    def leader(self) -> "GroupMember | None":
        return self.members.filter(leading=True).select_related("instance__server").first()


class MemberState(models.TextChoices):
    JOINING = "joining", _("joining")
    MEMBER = "member", _("member")
    LEAVING = "leaving", _("leaving")


class LagReason(models.TextChoices):
    """Why a member lags behind its group; the group page shows it."""

    NONE = "", _("not lagging")
    UNREACHABLE = "unreachable", _("was unreachable during a change")
    MISSED = "missed", _("missed a change of the keys or the settings")
    DRIFT = "drift", _("its files differ from the leading server")
    STAYED = "stayed", _("stayed in the group after a failed leave")
    QUARANTINE = "quarantine", _("its protocol is stopped by the quarantine")


class MemberQuerySet(models.QuerySet["GroupMember"]):
    def fall_behind(self, reason: LagReason) -> int:
        """Mark the members that are up to date as lagging for `reason`; returns how many."""
        return self.filter(lagging_since=None).update(
            lagging_since=timezone.now(), lagging_reason=reason
        )


class GroupMember(models.Model):
    """A protocol instance in a group; the lower `priority`, the earlier the relay picks it."""

    group = models.ForeignKey(
        ServerGroup, verbose_name=_("group"), on_delete=models.CASCADE, related_name="members"
    )
    instance = models.OneToOneField(
        "protocols.ProtocolInstance",
        verbose_name=_("protocol"),
        on_delete=models.CASCADE,
        related_name="group_member",
    )
    priority = models.PositiveIntegerField(_("priority"))
    # The server whose files are the identity of the group; its keys stay with the group.
    leading = models.BooleanField(_("leading server"), default=False)
    state = models.CharField(
        _("state"), max_length=16, choices=MemberState, default=MemberState.JOINING
    )
    joined_at = models.DateTimeField(_("joined at"), null=True, blank=True)
    # Since when the server misses key changes of the group: it was unreachable when one was
    # made. The relay skips it until the catch-up copies the group files onto it.
    lagging_since = models.DateTimeField(_("lagging since"), null=True, blank=True)
    lagging_reason = models.CharField(
        _("why it lags"), max_length=16, choices=LagReason, default=LagReason.NONE, blank=True
    )

    # While set, the relay skips the member: its server is blocked from Russia.
    quarantine = models.ForeignKey(
        "Quarantine",
        verbose_name=_("quarantine"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="members",
    )

    objects = MemberQuerySet.as_manager()

    class Meta:
        verbose_name = _("group member")
        verbose_name_plural = _("group members")
        ordering = ("group", "priority", "pk")
        constraints = (
            models.UniqueConstraint(
                fields=["group"],
                condition=models.Q(leading=True),
                name="groups_member_one_leader",
            ),
        )

    def __str__(self) -> str:
        return f"{self.group} · {self.instance.server}"

    @property
    def joined(self) -> bool:
        return self.state == MemberState.MEMBER

    @property
    def lagging(self) -> bool:
        return self.lagging_since is not None


class Quarantine(models.Model):
    """A member server blocked from Russia, kept out of its groups for a while.

    Started on a block of the server (`block`) in the groups that turn the quarantine on; their
    members on the server get `GroupMember.quarantine`. `stopped` holds the instances whose
    containers it stopped, started again at the end. Every time the server is still blocked
    at `until`, the quarantine goes on and `prolonged` grows.
    """

    server = models.ForeignKey(
        "servers.Server",
        verbose_name=_("server"),
        on_delete=models.CASCADE,
        related_name="quarantines",
    )
    block = models.ForeignKey(
        "servers.RussiaBlock",
        verbose_name=_("block"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="quarantines",
    )
    mode = models.CharField(_("mode"), max_length=16, choices=QuarantineMode)
    days = models.PositiveSmallIntegerField(_("days"))
    started_at = models.DateTimeField(_("started at"))
    until = models.DateTimeField(_("until"))
    ended_at = models.DateTimeField(_("ended at"), null=True, blank=True)
    stopped = models.JSONField(_("stopped instances"), default=list, blank=True)
    prolonged = models.PositiveSmallIntegerField(_("times prolonged"), default=0)

    class Meta:
        verbose_name = _("quarantine")
        verbose_name_plural = _("quarantines")
        ordering = ("-started_at",)

    def __str__(self) -> str:
        return f"{self.server_id} {self.started_at:%Y-%m-%d} - {self.until:%Y-%m-%d}"

    @property
    def open(self) -> bool:
        return self.ended_at is None
