"""Typed fields of a JSON object, with the error class of the format that reads it."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from typing import Any, TypeVar

from amnezia_core.errors import AmneziaFormatError

E = TypeVar("E", bound=StrEnum)


class Fields:
    """Reads the fields of one object; a missing field or one of another type is `error`.

    A message names the field and never its value, which may be a secret.
    """

    def __init__(self, data: Mapping[str, Any], error: type[AmneziaFormatError]) -> None:
        self._data = data
        self._error = error

    @classmethod
    def document(cls, text: str, version: int, error: type[AmneziaFormatError]) -> "Fields":
        """The object of a JSON file with a `version` the reader knows."""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as problem:
            raise error(f"The file is not valid JSON: {problem}") from problem
        if not isinstance(data, dict):
            raise error("The file must be a JSON object.")
        if data.get("version") != version:
            raise error(f"The file has unknown version {data.get('version')!r}.")
        return cls(data, error)

    def has(self, key: str) -> bool:
        """For a field that older files do not have."""
        return key in self._data

    def integer(self, key: str) -> int:
        value = self._data.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise self._error(f"{key!r} must be a non-negative integer.")
        return value

    def boolean(self, key: str) -> bool:
        value = self._data.get(key)
        if not isinstance(value, bool):
            raise self._error(f"{key!r} must be a boolean.")
        return value

    def string(self, key: str) -> str:
        value = self._data.get(key)
        if not isinstance(value, str):
            raise self._error(f"{key!r} must be a string.")
        return value

    def integers(self, key: str) -> tuple[int, ...]:
        values = self._data.get(key)
        if not isinstance(values, list) or not all(type(value) is int for value in values):
            raise self._error(f"{key!r} must be a list of integers.")
        return tuple(values)

    def strings(self, key: str) -> dict[str, str]:
        """An object that maps names to strings."""
        values = self._data.get(key)
        if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
            raise self._error(f"{key!r} must map names to strings.")
        return values

    def objects(self, key: str) -> "tuple[Fields, ...]":
        values = self._data.get(key)
        if not isinstance(values, list) or not all(isinstance(item, dict) for item in values):
            raise self._error(f"{key!r} must be a list of objects.")
        return tuple(Fields(item, self._error) for item in values)

    def choice(self, kind: type[E], key: str) -> E:
        try:
            return kind(self.string(key))
        except ValueError as problem:
            raise self._error(f"{key!r} has an unknown value.") from problem

    def address(self, key: str) -> IPv4Address:
        try:
            return IPv4Address(self.string(key))
        except ValueError as problem:
            raise self._error(f"{key!r} is not an IPv4 address.") from problem

    def interface(self, key: str) -> IPv4Interface:
        try:
            return IPv4Interface(self.string(key))
        except ValueError as problem:
            raise self._error(f"{key!r} is not an IPv4 interface address.") from problem

    def network(self, key: str) -> IPv4Network:
        try:
            return IPv4Network(self.string(key))
        except ValueError as problem:
            raise self._error(f"{key!r} is not an IPv4 network.") from problem

    def moment(self, key: str) -> datetime | None:
        """Unix time in seconds; None when the field is null or missing."""
        if self._data.get(key) is None:
            return None
        return datetime.fromtimestamp(self.integer(key), UTC)
