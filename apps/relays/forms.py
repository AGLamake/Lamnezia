"""Forms of the relay: the settings of the relay card, and the mode, sources and own entries of
the network list of a split group."""

from typing import Any
from urllib.parse import urlsplit

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.split_lists import SplitListError, Target
from apps.groups.models import ServerGroup
from apps.netlists.models import ListFormat
from apps.relays.models import Relay, SplitEntry, SplitSource
from apps.relays.services.split_lists import add_source


class RelaySettingsForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = Relay
        fields = ("check_interval", "failures")


class SplitListModeForm(forms.ModelForm):  # type: ignore[type-arg]
    """The mode of the network list; the view changes it through the service, not `save`."""

    class Meta:
        model = ServerGroup
        fields = ("list_mode",)


class SplitSourceForm(forms.Form):
    """A list the panel downloads every day: by HTTP or HTTPS, once per group."""

    url = forms.URLField(label=_("Address"), max_length=500, assume_scheme="https")
    kind = forms.ChoiceField(label=_("Format"), choices=[("", "---------"), *ListFormat.choices])

    def __init__(self, *args: Any, group: ServerGroup, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._group = group

    def clean_url(self) -> str:
        url: str = self.cleaned_data["url"]
        if urlsplit(url).scheme not in {"http", "https"}:
            raise forms.ValidationError(_("The list is downloaded by HTTP or HTTPS."))
        if self._group.split_sources.filter(network_list__url=url).exists():
            raise forms.ValidationError(_("The group already has this list."))
        return url

    def save(self) -> SplitSource:
        list_format = ListFormat(self.cleaned_data["kind"])
        return add_source(self._group, self.cleaned_data["url"], list_format)


class SplitEntryForm(forms.ModelForm):  # type: ignore[type-arg]
    """An own network or domain of the group, kept in the form the agent gets it."""

    class Meta:
        model = SplitEntry
        fields = ("value", "direction")

    def __init__(self, *args: object, group: ServerGroup, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.instance.group = group

    def clean_value(self) -> str:
        typed: str = self.cleaned_data["value"]
        if ":" in typed:
            raise forms.ValidationError(_("Only IPv4 networks are routed."))
        try:
            value = str(Target.parse(typed))
        except SplitListError:
            raise forms.ValidationError(_("Enter an IPv4 network or a domain name.")) from None
        if self.instance.group.split_entries.filter(value=value).exists():
            raise forms.ValidationError(_("The group already has this entry."))
        return value
