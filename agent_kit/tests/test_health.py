"""The health of a probed member or way out."""

from agent_kit.health import Health


def test_failures_count_until_an_answer() -> None:
    health = Health()
    health.record(False, 10)
    health.record(False, 20)
    assert (health.alive, health.failures, health.checked_at) == (False, 2, 20)

    health.record(True, 30)

    assert (health.alive, health.failures, health.checked_at) == (True, 0, 30)
