"""The cascade: its agent on a server, the exits, and the rules that choose an exit.

The agent takes the traffic of the clients of a server and sends it out through an exit, straight
out or nowhere, as the first matching rule of the server says; traffic no rule matches goes
straight out. An exit is shared: the rules of several servers may name it.
"""

import json
from datetime import date, datetime, time, timedelta
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import ClassVar

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Sum
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from amnezia_core import cascade, cascade_exits
from amnezia_core.awg import Peer, interface_params
from amnezia_core.cascade_exits import AwgExit, SocksExit
from amnezia_core.containers import WG_CONTAINERS
from amnezia_core.errors import CascadeFormatError
from amnezia_core.json_fields import Fields
from apps.cascade.services.health import CascadeHealth
from apps.cascade.services.image import IMAGE_VERSION, agent_digest
from apps.cascade.services.mismatch import CascadeMismatch
from apps.ssh.encryption import EncryptedTextField

SYNC_ERROR_LENGTH = 255
# The last day every month has.
MAX_LIMIT_DAY = 28


class CascadeAgent(models.Model):
    """A server that runs the agent container; `installed_at` is empty until it is installed."""

    server = models.OneToOneField(
        "servers.Server",
        verbose_name=_("server"),
        on_delete=models.CASCADE,
        related_name="cascade_agent",
    )
    installed_at = models.DateTimeField(_("installed at"), null=True, blank=True)
    # The image version the container was last built with and the digest of the agent the
    # panel last wrote (services/image.py).
    image_version = models.PositiveSmallIntegerField(_("image version"), default=0)
    agent_digest = models.CharField(_("agent digest"), max_length=64, blank=True)
    # Digest of the files the agent last got; a sync compares it with the panel.
    synced = models.CharField(_("synced digest"), max_length=64, blank=True)
    synced_at = models.DateTimeField(_("synced at"), null=True, blank=True)
    # Why the settings of the panel make no config for the agent; it keeps the previous one.
    sync_error = models.CharField(_("sync error"), max_length=SYNC_ERROR_LENGTH, blank=True)
    # The agent state as the monitor last read it (services/health.py).
    health = models.JSONField(_("health"), default=dict, blank=True)
    read_at = models.DateTimeField(_("state read at"), null=True, blank=True)
    # Why the last reading failed: an SSH error code, "bad_state" or "stale"; empty when it worked.
    read_error = models.CharField(_("reading error"), max_length=32, blank=True)
    # What the files on the server differ in from those the panel wrote (services/mismatch.py).
    mismatch = models.JSONField(_("settings mismatch"), default=dict, blank=True)
    # The byte counters of the exits and of their clients at the last reading
    # (services/exit_counters.py).
    exit_counters = models.JSONField(_("counters of the exits"), default=dict, blank=True)
    # Other containers in the networks the leak guard closes: those an install found and the
    # administrator has not agreed to yet, and those they agreed to.
    foreign = models.JSONField(_("containers to confirm"), default=list, blank=True)
    confirmed = models.JSONField(_("confirmed containers"), default=list, blank=True)

    class Meta:
        verbose_name = _("cascade agent")
        verbose_name_plural = _("cascade agents")

    def __str__(self) -> str:
        return str(self.server)

    @property
    def installed(self) -> bool:
        return self.installed_at is not None

    @property
    def image_outdated(self) -> bool:
        """The container was built from an older image: only a reinstall brings the new one."""
        return self.installed and self.image_version < IMAGE_VERSION

    @property
    def agent_outdated(self) -> bool:
        """The panel has not written the agent of its release yet."""
        return self.installed and self.agent_digest != agent_digest()

    @property
    def state(self) -> CascadeHealth | None:
        """The last trusted reading; None before one."""
        return CascadeHealth.load(self.health)

    @property
    def settings_mismatch(self) -> CascadeMismatch:
        return CascadeMismatch.load(self.mismatch)

    @property
    def mismatch_stays(self) -> bool:
        """The mismatch was judged again after the panel wrote the files: that did not mend it."""
        written, read = self.synced_at, self.read_at
        return bool(self.mismatch and self.synced and written and read and read > written)


class LimitAction(models.TextChoices):
    """What the panel does once an exit has used its traffic of the month."""

    SWITCH_OFF = "switch_off", _("switch the exit off until the next period")
    NOTIFY = "notify", _("only notify")


class ExitKind(models.TextChoices):
    MANAGED = "managed", _("server of the panel")
    AWG_CONFIG = "awg_config", _("AmneziaWG by a client config")
    SOCKS5 = "socks5", _("SOCKS5 proxy")
    WARP = "warp", _("Cloudflare WARP")


class ExitQuerySet(models.QuerySet["Exit"]):
    def offered_to(self, server_id: int) -> "ExitQuerySet":
        """The exits the rules of the server may name: not the WARP of another server."""
        return self.filter(models.Q(server=None) | models.Q(server=server_id))


class Exit(models.Model):
    """A way out for the traffic of the clients. The agent marks connections with the primary key
    of their exit."""

    name = models.CharField(_("name"), max_length=100, unique=True)
    kind = models.CharField(_("kind"), max_length=16, choices=ExitKind)
    # The protocol of a panel server the exit leads to. Its address, port and settings are read
    # from there, so the three fields below are empty.
    instance = models.OneToOneField(
        "protocols.ProtocolInstance",
        verbose_name=_("protocol"),
        on_delete=models.PROTECT,
        related_name="managed_exit",
        null=True,
        blank=True,
    )
    # The only server that uses a WARP exit: its registration has one key, and two servers with the
    # same key would cut each other off. Any other exit has none.
    server = models.OneToOneField(
        "servers.Server",
        verbose_name=_("server"),
        on_delete=models.CASCADE,
        related_name="warp_exit",
        null=True,
        blank=True,
    )
    host = models.CharField(_("host"), max_length=253, blank=True)
    port = models.PositiveIntegerField(_("port"), null=True, blank=True)
    # JSON of `AwgExit.to_dict` or `SocksExit.to_dict` (amnezia_core/cascade_exits.py); a WARP exit
    # has its registration there too (services/warp_api.py).
    settings = EncryptedTextField(_("settings"), blank=True)
    enabled = models.BooleanField(_("enabled"), default=True)
    # Bytes both ways, through all servers together.
    monthly_limit = models.PositiveBigIntegerField(_("traffic per month"), null=True, blank=True)
    limit_day = models.PositiveSmallIntegerField(
        _("day the month starts on"),
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_LIMIT_DAY)],
        help_text=_("From 1 to 28, as the provider of the exit counts."),
    )
    limit_action = models.CharField(
        _("when the traffic is used up"),
        max_length=16,
        choices=LimitAction,
        default=LimitAction.SWITCH_OFF,
    )
    speed_limit = models.PositiveIntegerField(
        _("speed limit, Mbit/s"),
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(cascade_exits.MAX_SPEED)],
        help_text=_("Each way, on each server with the cascade. Empty: no limit."),
    )

    objects = ExitQuerySet.as_manager()

    class Meta:
        verbose_name = _("exit")
        verbose_name_plural = _("exits")
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    @property
    def address(self) -> str:
        """Where the exit is reached, for people."""
        if self.instance is not None:
            return f"{self.instance.server.host}:{self.instance.port}"
        return f"{self.host}:{self.port}"

    @property
    def period_start(self) -> date:
        """The first day of the month the traffic is counted for now."""
        today = timezone.localdate()
        if today.day >= self.limit_day:
            return today.replace(day=self.limit_day)
        return (today.replace(day=1) - timedelta(days=1)).replace(day=self.limit_day)

    @property
    def period_end(self) -> date:
        """The day the next month of the exit starts on."""
        return (self.period_start.replace(day=1) + timedelta(days=32)).replace(day=self.limit_day)

    @property
    def used(self) -> int:
        """Bytes through the exit in the current month."""
        start = timezone.make_aware(datetime.combine(self.period_start, time()))
        hours = self.hours.filter(hour__gte=start)
        return hours.aggregate(total=Sum(F("bytes_out") + F("bytes_in")))["total"] or 0

    @property
    def used_up(self) -> bool:
        return self.monthly_limit is not None and self.used >= self.monthly_limit

    @property
    def switched_off(self) -> bool:
        """The limit keeps the exit off: the rules act as if it had failed. A new month or a
        higher limit brings it back by itself."""
        return self.limit_action == LimitAction.SWITCH_OFF and self.used_up

    def as_core(self, way: AwgExit | SocksExit, *, works: bool = True) -> cascade_exits.Exit:
        enabled = works and self.enabled and not self.switched_off
        return cascade_exits.Exit(self.pk, way, enabled, self.speed_limit or 0)

    def to_core_for(self, server_id: int) -> cascade_exits.Exit:
        """The exit as the agent of the server gets it: through a panel server each agent goes as
        a peer of its own. CascadeFormatError if the agent would not take it."""
        if self.server_id not in (None, server_id):
            raise CascadeFormatError(f"The exit {self} belongs to another server.")
        if self.instance is None:
            return self.to_core()
        if self.instance.server_id == server_id:
            raise CascadeFormatError(f"The exit {self} leads to the server itself.")
        peer = self.peers.filter(agent__server=server_id, host_number__isnull=False).first()
        if peer is None:
            raise CascadeFormatError(f"The exit {self} has no service peer for this server yet.")
        return peer.to_core()

    def to_core(self) -> cascade_exits.Exit:
        """The exit by its own settings; CascadeFormatError if the agent would not take it."""
        endpoint = cascade_exits.Endpoint(self.host, self.port or 0)
        settings = Fields(json.loads(self.settings), CascadeFormatError)
        way = (
            cascade_exits.SocksExit if self.kind == ExitKind.SOCKS5 else cascade_exits.AwgExit
        ).read(endpoint, settings)
        return self.as_core(way)


class HourlyTraffic(models.Model):
    """Bytes through an exit within one hour: out to the exit and in from it. Only how much:
    where the traffic went is not known. `grouped_by` are the fields a row is one of."""

    grouped_by: ClassVar[tuple[str, ...]]

    hour = models.DateTimeField(_("hour"))
    bytes_out = models.PositiveBigIntegerField(_("sent, bytes"), default=0)
    bytes_in = models.PositiveBigIntegerField(_("received, bytes"), default=0)

    class Meta:
        abstract = True


class ExitTrafficHourly(HourlyTraffic):
    """The traffic of an exit, from all servers. The month of its limit is summed from it."""

    grouped_by = ("exit_id",)

    exit = models.ForeignKey(Exit, on_delete=models.CASCADE, related_name="hours")

    class Meta:
        verbose_name = _("hourly traffic of an exit")
        verbose_name_plural = _("hourly traffic of exits")
        constraints = (
            models.UniqueConstraint(fields=["exit", "hour"], name="cascade_exit_hour_once"),
        )

    def __str__(self) -> str:
        return f"{self.exit} · {self.hour:%Y-%m-%d %H:00}"


class ExitKeyTrafficHourly(HourlyTraffic):
    """The traffic of a key through an exit."""

    grouped_by = ("exit_id", "key_id")

    exit = models.ForeignKey(Exit, on_delete=models.CASCADE, related_name="key_hours")
    key = models.ForeignKey(
        "keys.AccessKey", on_delete=models.CASCADE, related_name="cascade_exit_hours"
    )

    class Meta:
        verbose_name = _("hourly traffic of a key through an exit")
        verbose_name_plural = _("hourly traffic of keys through exits")
        constraints = (
            models.UniqueConstraint(
                fields=["exit", "key", "hour"], name="cascade_exit_key_hour_once"
            ),
        )
        indexes = (models.Index(fields=["exit", "hour"], name="cascade_exit_key_by_hour"),)

    def __str__(self) -> str:
        return f"{self.exit} · {self.key} · {self.hour:%Y-%m-%d %H:00}"


class ExitPeer(models.Model):
    """The service peer of one agent on the panel server of a managed exit.

    Saved with its keys before it is put on the server, so a repeated run adds the same peer.
    Without an agent it is left over from a removed cascade; it goes with its exit.
    """

    exit = models.ForeignKey(Exit, on_delete=models.CASCADE, related_name="peers")
    agent = models.ForeignKey(
        CascadeAgent, on_delete=models.SET_NULL, related_name="exit_peers", null=True
    )
    private_key = EncryptedTextField(_("private key"))
    public_key = models.CharField(_("public key"), max_length=64, unique=True)
    # The place of the peer in the client subnet; empty until the server has given it one. A move
    # of the subnet keeps the place of every client, so the address follows by itself.
    host_number = models.PositiveIntegerField(_("place in the subnet"), null=True)

    class Meta:
        verbose_name = _("service peer of an exit")
        verbose_name_plural = _("service peers of exits")
        constraints = (
            models.UniqueConstraint(fields=["exit", "agent"], name="cascade_exit_peer_once"),
        )

    def __str__(self) -> str:
        return f"{self.exit} · {self.agent}"

    @property
    def address(self) -> IPv4Address | None:
        """The tunnel address now; None before the peer is placed or out of a smaller subnet."""
        instance = self.exit.instance
        if instance is None or self.host_number is None:
            return None
        network = IPv4Network(instance.subnet)
        return network[self.host_number] if self.host_number < network.num_addresses else None

    def to_peer(self) -> Peer:
        """The peer as the config of the exit server has it."""
        assert self.exit.instance is not None
        preshared_key = self.exit.instance.preshared_key or None
        return Peer(self.public_key, (f"{self.address}/32",), preshared_key)

    def to_core(self) -> cascade_exits.Exit:
        """The exit through this peer, by the settings the panel server has now. While its
        container is removed the exit is off, so the rules act as if it had failed."""
        instance, address = self.exit.instance, self.address
        if instance is None or address is None:
            raise CascadeFormatError(f"The exit {self.exit} has no address for this server.")
        names = interface_params(WG_CONTAINERS[instance.container])
        way = cascade_exits.AwgExit(
            endpoint=cascade_exits.Endpoint(instance.server.host, instance.port),
            private_key=self.private_key,
            address=IPv4Interface((address, 32)),
            server_public_key=instance.public_key,
            preshared_key=instance.preshared_key,
            awg_params={name: instance.params[name] for name in names if instance.params.get(name)},
            mtu=min(instance.mtu, cascade_exits.MAX_MTU),
        )
        return self.exit.as_core(way, works=not instance.removed)


class RuleAction(models.TextChoices):
    EXITS = cascade.Action.EXITS.value, _("through exits")
    DIRECT = cascade.Action.DIRECT.value, _("straight out")
    BLOCK = cascade.Action.BLOCK.value, _("block")


class FailurePolicy(models.TextChoices):
    """What a rule does while none of its exits works; `next` tries them in order, then blocks."""

    DIRECT = cascade.OnFailure.DIRECT.value, _("straight out")
    BLOCK = cascade.OnFailure.BLOCK.value, _("block")
    NEXT = cascade.OnFailure.NEXT.value, _("next exit, then block")


class RuleAudience(models.TextChoices):
    """Whose traffic a rule takes."""

    ALL = "all", _("all clients")
    KEYS = "keys", _("chosen keys")
    PLAN = "plan", _("clients with a plan")


class CascadeRule(models.Model):
    """One rule of a server; the first rule that matches the client and the address decides.

    A rule for keys or a plan never widens to everyone: with no client left it matches nobody.
    """

    server = models.ForeignKey(
        "servers.Server",
        verbose_name=_("server"),
        on_delete=models.CASCADE,
        related_name="cascade_rules",
    )
    position = models.PositiveSmallIntegerField(_("position"), default=0)
    audience = models.CharField(
        _("clients"), max_length=16, choices=RuleAudience, default=RuleAudience.ALL
    )
    keys = models.ManyToManyField(
        "keys.AccessKey",
        verbose_name=_("keys"),
        through="RuleKey",
        related_name="cascade_rules",
        blank=True,
    )
    plan = models.ForeignKey(
        "plans.Plan",
        verbose_name=_("plan"),
        on_delete=models.PROTECT,
        related_name="cascade_rules",
        null=True,
        blank=True,
    )
    everywhere = models.BooleanField(_("all traffic"), default=True)
    networks = models.JSONField(
        _("networks"), default=list, blank=True, help_text=_("Unless the rule takes all traffic.")
    )
    domains = models.JSONField(
        _("domains"), default=list, blank=True, help_text=_("Unless the rule takes all traffic.")
    )
    lists = models.ManyToManyField(
        "netlists.NetworkList",
        verbose_name=_("network lists"),
        through="RuleList",
        related_name="rules",
        blank=True,
    )
    action = models.CharField(_("action"), max_length=16, choices=RuleAction)
    exits = models.ManyToManyField(
        Exit, verbose_name=_("exits"), through="RuleExit", related_name="rules", blank=True
    )
    balance = models.BooleanField(_("share the clients among the exits"), default=False)
    on_failure = models.CharField(
        _("when the exits fail"), max_length=16, choices=FailurePolicy, default=FailurePolicy.BLOCK
    )

    class Meta:
        verbose_name = _("cascade rule")
        verbose_name_plural = _("cascade rules")
        ordering = ("server", "position", "pk")
        constraints = (
            models.CheckConstraint(
                condition=models.Q(audience="plan", plan__isnull=False)
                | (~models.Q(audience="plan") & models.Q(plan__isnull=True)),
                name="cascade_rule_plan_named",
            ),
        )

    def __str__(self) -> str:
        return f"{self.server} · {self.position}"

    def to_core(self) -> cascade.Rule:
        """The rule as the agent gets it; CascadeFormatError if the agent would not take it."""
        return cascade.Rule(
            number=self.pk,
            action=cascade.Action(self.action),
            exits=tuple(step.exit_id for step in self.steps.all()),
            balance=self.balance,
            on_failure=cascade.OnFailure(self.on_failure),
            selected=self.selected,
            everywhere=self.everywhere,
            networks=self.by_networks,
            domains=not self.everywhere and bool(self.domains),
        )

    @property
    def by_networks(self) -> bool:
        """Whether the rule matches networks: not one for all traffic or for domains alone. A
        rule left with nothing counts, so it is refused rather than matching nothing."""
        if self.everywhere:
            return False
        return bool(self.networks) or bool(self.lists.all()) or not self.domains

    @property
    def selected(self) -> bool:
        """Whether only the clients in the file of the rule are its clients."""
        return self.audience != RuleAudience.ALL

    @property
    def all_networks(self) -> list[IPv4Network]:
        """The own networks and those of the lists; CascadeFormatError while a list has none yet:
        without them its traffic would go past the rule."""
        found = [IPv4Network(network) for network in self.networks]
        for network_list in self.lists.all():
            if not network_list.size:
                raise CascadeFormatError(f"The list {network_list} has no networks yet.")
            found += network_list.stored
        return found


class RuleExit(models.Model):
    """An exit of a rule and its turn there. An exit a rule uses is not deleted."""

    rule = models.ForeignKey(CascadeRule, on_delete=models.CASCADE, related_name="steps")
    # Not PROTECT: with its server a WARP exit goes together with the rules that use it.
    exit = models.ForeignKey(Exit, on_delete=models.RESTRICT, related_name="steps")
    position = models.PositiveSmallIntegerField(_("position"), default=0)

    class Meta:
        verbose_name = _("exit of a rule")
        verbose_name_plural = _("exits of a rule")
        ordering = ("position", "pk")
        constraints = (
            models.UniqueConstraint(fields=["rule", "exit"], name="cascade_rule_exit_once"),
        )

    def __str__(self) -> str:
        return f"{self.rule} → {self.exit}"


class RuleKey(models.Model):
    """A key a rule is for. A deleted key leaves the rule."""

    rule = models.ForeignKey(CascadeRule, on_delete=models.CASCADE, related_name="key_uses")
    key = models.ForeignKey(
        "keys.AccessKey", on_delete=models.CASCADE, related_name="cascade_rule_uses"
    )

    class Meta:
        verbose_name = _("key of a rule")
        verbose_name_plural = _("keys of a rule")
        ordering = ("pk",)
        constraints = (
            models.UniqueConstraint(fields=["rule", "key"], name="cascade_rule_key_once"),
        )

    def __str__(self) -> str:
        return f"{self.rule} → {self.key}"


class RuleList(models.Model):
    """A network list of a rule. A list a rule uses is not deleted."""

    rule = models.ForeignKey(CascadeRule, on_delete=models.CASCADE, related_name="list_uses")
    network_list = models.ForeignKey(
        "netlists.NetworkList", on_delete=models.PROTECT, related_name="rule_uses"
    )

    class Meta:
        verbose_name = _("network list of a rule")
        verbose_name_plural = _("network lists of a rule")
        ordering = ("pk",)
        constraints = (
            models.UniqueConstraint(fields=["rule", "network_list"], name="cascade_rule_list_once"),
        )

    def __str__(self) -> str:
        return f"{self.rule} → {self.network_list}"
