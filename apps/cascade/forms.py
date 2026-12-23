"""The forms that add an exit: by a client config (text, a link or a file) or a SOCKS5 proxy."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.awg_import import AwgImportError, ImportProblem, read_awg_exit
from amnezia_core.cascade_exits import AwgExit, Endpoint, SocksExit
from amnezia_core.errors import CascadeFormatError
from apps.cascade.models import Exit

MAX_CONFIG_SIZE = 64 * 1024

# `field` is the name of the wrong line; its value may be a key and is never shown.
IMPORT_PROBLEMS = {
    ImportProblem.BAD_LINK: _("The vpn:// link is damaged: copy it whole."),
    ImportProblem.NO_WIREGUARD: _("The link has neither AmneziaWG nor WireGuard."),
    ImportProblem.NO_CLIENT: _(
        "The link has no client config. Share a connection for one user in the Amnezia app."
    ),
    ImportProblem.NOT_A_CONFIG: _(
        "This is not a client config: it needs one [Interface] and one [Peer] section."
    ),
    ImportProblem.BAD_KEY: _("The line %(field)s has no valid key."),
    ImportProblem.BAD_ADDRESS: _("The line Address has no valid IPv4 address."),
    ImportProblem.BAD_ENDPOINT: _(
        "The line Endpoint needs an IPv4 address or a domain name, and a port."
    ),
    ImportProblem.BAD_VALUE: _("The line %(field)s has a value AmneziaWG does not take."),
}


class ExitForm(forms.Form):
    """An exit with a name of its own; a valid form has it in `way`."""

    way: AwgExit | SocksExit

    name = forms.CharField(label=_("Name of the exit"), max_length=100)

    def clean_name(self) -> str:
        name: str = self.cleaned_data["name"]
        if Exit.objects.filter(name=name).exists():
            raise forms.ValidationError(_("There is an exit with this name already."))
        return name


class ExitImportForm(ExitForm):
    """An AmneziaWG or WireGuard server by its client config."""

    config = forms.CharField(
        label=_("Client config or vpn:// link"),
        required=False,
        max_length=MAX_CONFIG_SIZE,
        widget=forms.Textarea(attrs={"rows": 4, "autocomplete": "off", "spellcheck": "false"}),
    )
    upload = forms.FileField(label=_("Or a .conf file"), required=False)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if self.errors:
            return data
        if bool(data.get("config")) == bool(data.get("upload")):
            raise forms.ValidationError(_("Paste a config or choose a file, one of the two."))
        try:
            self.way = read_awg_exit(data["config"] or self._uploaded(data["upload"]))
        except AwgImportError as error:
            message = IMPORT_PROBLEMS[error.problem] % {"field": error.field}
            raise forms.ValidationError(message) from error
        return data

    @staticmethod
    def _uploaded(upload: Any) -> str:
        if upload.size > MAX_CONFIG_SIZE:
            raise forms.ValidationError(_("The file is too large for a client config."))
        try:
            text: str = upload.read().decode()
        except UnicodeDecodeError as error:
            raise AwgImportError(ImportProblem.NOT_A_CONFIG) from error
        return text


class ExitProxyForm(ExitForm):
    """A SOCKS5 proxy; the page never shows its password again."""

    host = forms.CharField(label=_("Address of the proxy"), max_length=253)
    port = forms.IntegerField(label=_("Port"), min_value=1, max_value=65535)
    username = forms.CharField(
        label=_("Login"),
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    password = forms.CharField(
        label=_("Password"),
        required=False,
        max_length=255,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_host(self) -> str:
        host: str = self.cleaned_data["host"]
        try:
            Endpoint(host, 1)
        except CascadeFormatError as error:
            message = _("The address of the proxy must be an IPv4 address or a domain name.")
            raise forms.ValidationError(message) from error
        return host

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if self.errors:
            return data
        if bool(data["username"]) != bool(data["password"]):
            raise forms.ValidationError(_("Enter both the login and the password, or neither."))
        try:
            endpoint = Endpoint(data["host"], data["port"])
            self.way = SocksExit(endpoint, data["username"], data["password"])
        except CascadeFormatError as error:
            message = _("The login or the password is too long or has a control character.")
            raise forms.ValidationError(message) from error
        return data
