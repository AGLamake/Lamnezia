"""Domain names typed by an administrator: one strict form for lists, rules and resolver configs.

Only letters, digits and hyphens survive it, so a name cannot add anything to a config.
"""

import re

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_LENGTH = 253


def domain_name(value: str) -> str:
    """The name in its ASCII (punycode) lower-case form; ValueError for anything else."""
    name = value.strip().rstrip(".").encode("idna").decode().lower()
    labels = name.split(".")
    valid = len(labels) > 1 and all(_LABEL.fullmatch(label) for label in labels)
    if not valid or len(name) > _LENGTH or labels[-1].isdigit():
        raise ValueError("Not a domain name.")
    return name
