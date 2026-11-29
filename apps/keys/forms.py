from typing import Any, cast

from django import forms
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.core.services.site_settings import cached_settings
from apps.keys.models import AccessKey, KeyStatus
from apps.keys.services.address import KeyAddress
from apps.keys.services.pair import ProtocolPair
from apps.keys.services.zone import KeyZone

QUOTA_REACHED = _("Your users hold as many keys as your quota allows.")
PAIR_MISMATCH = _("Choose a VLESS key for an AWG one or the other way round.")


class KeyFilterForm(forms.Form):
    status = forms.ChoiceField(
        label=_("Status"), choices=[("", _("Any")), *KeyStatus.choices], required=False
    )
    source = forms.ChoiceField(label=_("Server"), required=False)
    owner = forms.CharField(label=_("Owner"), required=False)
    no_owner = forms.BooleanField(label=_("Without owner"), required=False)

    def __init__(self, *args: Any, zone: KeyZone, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        sources = set(zone.keys().values_list("source", flat=True).distinct())
        titles = zone.titles()
        choices = [(s, titles.get(s, s)) for s in sorted(sources | titles.keys())]
        cast(forms.ChoiceField, self.fields["source"]).choices = [("", _("Any")), *choices]

    def filter(self, keys: QuerySet[AccessKey]) -> QuerySet[AccessKey]:
        if not self.is_valid():
            return keys
        data = self.cleaned_data
        if data["status"]:
            keys = keys.filter(status=data["status"])
        if data["source"]:
            keys = keys.filter(source=data["source"])
        if data["owner"]:
            keys = keys.filter(user__username__icontains=data["owner"])
        if data["no_owner"]:
            keys = keys.filter(user=None)
        return keys


class KeyIssueForm(forms.Form):
    """One key, or a pair of AWG and VLESS keys when a second server is chosen."""

    user = forms.ModelChoiceField(label=_("User"), queryset=User.objects.none())
    source = forms.ChoiceField(label=_("Server"))
    second_source = forms.ChoiceField(
        label=_("Second protocol"),
        required=False,
        help_text=_(
            "A VLESS key for an AWG one or the other way round, on the same server or another: "
            "if one protocol is blocked, the other one stays."
        ),
    )
    name = forms.CharField(label=_("Device name"), max_length=100)

    def __init__(self, *args: Any, zone: KeyZone, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._zone = zone
        self.fields["user"].queryset = zone.owners()  # type: ignore[attr-defined]
        titles = zone.issue_titles()
        cast(forms.ChoiceField, self.fields["source"]).choices = list(titles.items())
        self._pair = ProtocolPair(titles)
        if not self._pair.possible:  # no AWG or no XRay to issue on
            del self.fields["second_source"]
            return
        second = cast(forms.ChoiceField, self.fields["second_source"])
        second.choices = [("", _("None")), *self._pair.titles(titles).items()]
        if cached_settings.get().second_protocol:
            second.initial = self._pair.partner(next(iter(titles)))

    @property
    def sources(self) -> list[str]:
        """Where the keys go: the server, then the one of the second protocol if chosen."""
        data = self.cleaned_data
        return [source for source in (data["source"], data.get("second_source")) if source]

    def clean(self) -> dict[str, Any]:
        super().clean()
        source, second = self.cleaned_data.get("source"), self.cleaned_data.get("second_source")
        if self._zone.quota_reached(adding=2 if second else 1):
            raise forms.ValidationError(QUOTA_REACHED)
        if source and second and not self._pair.pairs(source, second):
            self.add_error("second_source", PAIR_MISMATCH)
        return self.cleaned_data


class KeyAssignForm(forms.Form):
    user = forms.ModelChoiceField(label=_("User"), queryset=User.objects.none())

    def __init__(self, *args: Any, zone: KeyZone, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = zone.owners()  # type: ignore[attr-defined]


class KeyAddressForm(forms.Form):
    """The server address the profile of the key sends clients to."""

    host = forms.ChoiceField(
        label=_("Server address"),
        help_text=_(
            "Another address of the server for a user whose provider blocks its own one. "
            "The owner imports the key again."
        ),
    )

    def __init__(self, *args: Any, address: KeyAddress, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["host"]
        field.initial = address.current
        field.choices = [(host, host) for host in address.choices]  # type: ignore[attr-defined]


class KeyBulkForm(forms.Form):
    """A state change for the keys ticked in the list; keys outside the zone are not offered."""

    action = forms.ChoiceField(
        label=_("With the ticked keys"),
        choices=[("disable", _("Disable")), ("enable", _("Enable")), ("revoke", _("Revoke"))],
    )
    keys = forms.ModelMultipleChoiceField(queryset=AccessKey.objects.none())

    def __init__(self, *args: Any, zone: KeyZone, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["keys"].queryset = zone.keys()  # type: ignore[attr-defined]
