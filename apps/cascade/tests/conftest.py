"""Fixtures of the cascade agent tests: a network and a Docker in memory."""

import pytest

from apps.cascade.tests.fake_network import FakeDocker, FakeNetwork


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> FakeNetwork:
    fake = FakeNetwork()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def docker() -> FakeDocker:
    return FakeDocker()
