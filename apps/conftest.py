from collections.abc import Iterator

import pytest
from django.core.signals import request_finished
from django.utils import translation

from apps.core.services.site_settings import cached_settings


@pytest.fixture(autouse=True)
def _fresh_site_settings() -> Iterator[None]:
    """Each test rolls the database back, so no test may see SiteSettings cached by another."""
    yield
    cached_settings.invalidate()


def _forget_language(**kwargs: object) -> None:
    translation.deactivate()


@pytest.fixture(autouse=True)
def _default_language() -> Iterator[None]:
    """A request activates the language of its user for the thread and leaves it there.

    The test client sends `request_finished` once it has the response, so the test goes on
    in the default language whatever language the page was in.
    """
    translation.deactivate()
    request_finished.connect(_forget_language)
    yield
    request_finished.disconnect(_forget_language)
    translation.deactivate()
