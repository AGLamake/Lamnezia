"""The own fields of the form of a cascade rule: the keys and the domains."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from amnezia_core.domain_names import domain_name

# More would make the config of the resolver slow to load.
MAX_DOMAINS = 500


class KeysField(forms.ModelMultipleChoiceField):  # type: ignore[type-arg]
    def label_from_instance(self, obj: Any) -> str:
        return " · ".join(str(part) for part in (obj.name, obj.user, obj.client_ip) if part)


class DomainsField(forms.CharField):
    """Domain names, one per line; the value is a sorted tuple of them in their ASCII form."""

    def __init__(self) -> None:
        super().__init__(
            label=_("Domains"),
            required=False,
            widget=forms.Textarea(attrs={"rows": 4, "spellcheck": "false"}),
            help_text=_(
                "One per line; subdomains are included. Works for clients that resolve names "
                "through this server: with their own DNS, DoH or AmneziaDNS only the addresses "
                "the server finds for these exact names match."
            ),
        )

    def clean(self, value: Any) -> tuple[str, ...]:
        text = super().clean(value)
        found = set()
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                found.add(domain_name(line))
            except ValueError as error:
                message = _("Line %(number)d is not a domain name.")
                raise forms.ValidationError(message, params={"number": number}) from error
        if len(found) > MAX_DOMAINS:
            message = _("A rule takes up to %(limit)d domains.")
            raise forms.ValidationError(message, params={"limit": MAX_DOMAINS})
        return tuple(sorted(found))
