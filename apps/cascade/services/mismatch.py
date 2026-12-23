"""What differs between the files of the agent on the server and those the panel would write.

The monitor compares SHA-256 sums taken on the server: the config holds keys and passwords, and
they do not travel back to the panel.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any


@dataclass(frozen=True)
class CascadeMismatch:
    """Names of the files with other content (`changed`), those the server lacks (`missing`) and
    those the panel does not have (`foreign`). False when the server has exactly what it should."""

    changed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    foreign: tuple[str, ...] = ()

    @classmethod
    def of(cls, wanted: Mapping[str, bytes], found: Mapping[str, str]) -> "CascadeMismatch":
        """`wanted` is the content of each file, `found` the sums read on the server."""
        sums = {name: sha256(content).hexdigest() for name, content in wanted.items()}
        both = sums.keys() & found.keys()
        return cls(
            changed=tuple(sorted(name for name in both if sums[name] != found[name])),
            missing=tuple(sorted(sums.keys() - found.keys())),
            foreign=tuple(sorted(found.keys() - sums.keys())),
        )

    def __bool__(self) -> bool:
        return bool(self.changed or self.missing or self.foreign)

    def to_dict(self) -> dict[str, list[str]]:
        """The stored form; an empty dict when nothing differs."""
        if not self:
            return {}
        return {
            "changed": list(self.changed),
            "missing": list(self.missing),
            "foreign": list(self.foreign),
        }

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> "CascadeMismatch":
        return cls(**{key: tuple(data.get(key, ())) for key in ("changed", "missing", "foreign")})
