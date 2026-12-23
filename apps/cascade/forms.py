"""The form that imports an exit from a client config: pasted text, a link or a file."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.awg_import import AwgImportError, ImportProblem, read_awg_exit
from amnezia_core.cascade_exits import AwgExit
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


class ExitImportForm(forms.Form):
    """An AmneziaWG or WireGuard server by its client config; `way` is what was read."""

    way: AwgExit

    name = forms.CharField(label=_("Name of the exit"), max_length=100)
    config = forms.CharField(
        label=_("Client config or vpn:// link"),
        required=False,
        max_length=MAX_CONFIG_SIZE,
        widget=forms.Textarea(attrs={"rows": 4, "autocomplete": "off", "spellcheck": "false"}),
    )
    upload = forms.FileField(label=_("Or a .conf file"), required=False)

    def clean_name(self) -> str:
        name: str = self.cleaned_data["name"]
        if Exit.objects.filter(name=name).exists():
            raise forms.ValidationError(_("There is an exit with this name already."))
        return name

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
