"""The cascade: its agent on a server, the exits, and the rules that choose an exit.

The agent takes the traffic of the clients of a server and sends it out through an exit, straight
out or nowhere, as the first matching rule of the server says; traffic no rule matches goes
straight out. An exit is shared: the rules of several servers may name it.
"""

import json
from ipaddress import IPv4Network

from django.db import models
from django.utils.translation import gettext_lazy as _

from amnezia_core import cascade, cascade_exits
from amnezia_core.errors import CascadeFormatError
from amnezia_core.json_fields import Fields
from apps.cascade.services.health import CascadeHealth
from apps.cascade.services.image import IMAGE_VERSION, agent_digest
from apps.cascade.services.mismatch import CascadeMismatch
from apps.ssh.encryption import EncryptedTextField

SYNC_ERROR_LENGTH = 255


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


class ExitKind(models.TextChoices):
    AWG_CONFIG = "awg_config", _("AmneziaWG by a client config")
    SOCKS5 = "socks5", _("SOCKS5 proxy")


class Exit(models.Model):
    """A way out for the traffic of the clients. The agent marks connections with the primary key
    of their exit."""

    name = models.CharField(_("name"), max_length=100, unique=True)
    kind = models.CharField(_("kind"), max_length=16, choices=ExitKind)
    host = models.CharField(_("host"), max_length=253)
    port = models.PositiveIntegerField(_("port"))
    # JSON of `AwgExit.to_dict` or `SocksExit.to_dict` (amnezia_core/cascade_exits.py).
    settings = EncryptedTextField(_("settings"))
    enabled = models.BooleanField(_("enabled"), default=True)

    class Meta:
        verbose_name = _("exit")
        verbose_name_plural = _("exits")
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    def to_core(self) -> cascade_exits.Exit:
        """The exit as the agent gets it; CascadeFormatError if the agent would not take it."""
        endpoint = cascade_exits.Endpoint(self.host, self.port)
        settings = Fields(json.loads(self.settings), CascadeFormatError)
        way = (
            cascade_exits.SocksExit if self.kind == ExitKind.SOCKS5 else cascade_exits.AwgExit
        ).read(endpoint, settings)
        return cascade_exits.Exit(self.pk, way, self.enabled)


class RuleAction(models.TextChoices):
    EXITS = cascade.Action.EXITS.value, _("through exits")
    DIRECT = cascade.Action.DIRECT.value, _("straight out")
    BLOCK = cascade.Action.BLOCK.value, _("block")


class FailurePolicy(models.TextChoices):
    """What a rule does while none of its exits works; `next` tries them in order, then blocks."""

    DIRECT = cascade.OnFailure.DIRECT.value, _("straight out")
    BLOCK = cascade.OnFailure.BLOCK.value, _("block")
    NEXT = cascade.OnFailure.NEXT.value, _("next exit, then block")


class CascadeRule(models.Model):
    """One rule of a server for all its clients; the first rule that matches decides."""

    server = models.ForeignKey(
        "servers.Server",
        verbose_name=_("server"),
        on_delete=models.CASCADE,
        related_name="cascade_rules",
    )
    position = models.PositiveSmallIntegerField(_("position"), default=0)
    everywhere = models.BooleanField(_("all traffic"), default=True)
    networks = models.JSONField(
        _("networks"), default=list, blank=True, help_text=_("Unless the rule takes all traffic.")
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
            everywhere=self.everywhere,
            networks=not self.everywhere,
        )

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
    exit = models.ForeignKey(Exit, on_delete=models.PROTECT, related_name="steps")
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
