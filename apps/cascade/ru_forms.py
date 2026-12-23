"""The form of the choice for Russian addresses: as usual, dropped, or through an exit."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.cascade.models import Exit
from apps.cascade.rule_forms import EXIT_NOT_READY, exits_of, ready_for
from apps.cascade.services.ru_addresses import RuMode
from apps.servers.models import Server


class RuAddressesForm(forms.Form):
    mode = forms.ChoiceField(label=_("Russian addresses"), choices=RuMode.choices)
    way = forms.ModelChoiceField(Exit.objects.none(), label=_("Exit"), required=False)

    def __init__(self, *args: Any, server: Server, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._server = server
        self.fields["way"].queryset = exits_of(server)  # type: ignore[attr-defined]

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("mode") != RuMode.EXIT:
            data["way"] = None
        elif data.get("way") is None:
            self.add_error("way", _("Choose an exit."))
        elif not ready_for(data["way"], self._server):
            self.add_error("way", EXIT_NOT_READY)
        return data
