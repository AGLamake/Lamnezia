"""The choice of the XRay transport on the install and the settings pages."""

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.xray import RAW
from amnezia_core.xray_xhttp import XHTTP


def transport_field(*, required: bool = True) -> forms.ChoiceField:
    return forms.ChoiceField(
        label=_("XRay transport"),
        required=required,
        initial=RAW,
        choices=((RAW, _("RAW (TCP), the default of the Amnezia app")), (XHTTP, "XHTTP")),
        help_text=_(
            "XHTTP sends the traffic as ordinary HTTP/2 requests: one more option where RAW is "
            "blocked. Its keys need Amnezia 5.0 or newer, and sing-box clients do not support it."
        ),
    )
