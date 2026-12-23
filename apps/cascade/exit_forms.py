"""The form of the limits of an exit: traffic of a month and speed."""

from decimal import Decimal
from typing import ClassVar

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.cascade.models import Exit
from apps.plans.forms import GigabytesField


class ExitLimitsForm(forms.ModelForm):  # type: ignore[type-arg]
    monthly_limit = GigabytesField(
        label=_("Traffic per month"),
        min_value=Decimal("0.001"),
        help_text=_("In GB, both ways and through all servers together. Empty: no limit."),
    )

    class Meta:
        model = Exit
        fields: ClassVar = ("monthly_limit", "limit_day", "limit_action", "speed_limit")
