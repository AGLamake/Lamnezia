"""Health of what an agent probes, a member or a way out: the last answer and the failures."""

from dataclasses import dataclass


@dataclass
class Health:
    """The last probe and how many failed in a row."""

    alive: bool = False
    failures: int = 0
    checked_at: int | None = None

    def record(self, alive: bool, now: int) -> None:
        self.alive, self.checked_at = alive, now
        self.failures = 0 if alive else self.failures + 1
