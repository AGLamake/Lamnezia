"""The address of an exit server by its name."""

import socket

from amnezia_core.cascade_exits import Endpoint


def resolve(endpoint: Endpoint) -> Endpoint:
    """The endpoint by address: a program that goes there would itself wait for a name for
    minutes, or never ask again. socket.gaierror without DNS."""
    found = socket.getaddrinfo(endpoint.host, endpoint.port, socket.AF_INET, socket.SOCK_DGRAM)
    return Endpoint(str(found[0][4][0]), endpoint.port)
