"""Coding-agent RLVR tasksets."""

import socket as _socket
import sys as _sys

if _sys.platform == "win32":
    # shortcut: prefer IPv4 in getaddrinfo so verifiers EgressProxy does not stall on dead Windows IPv6 routes; remove when upstream adds Happy Eyeballs
    _orig_getaddrinfo = _socket.getaddrinfo

    def _ipv4_first_getaddrinfo(*args: object, **kwargs: object) -> list:
        return sorted(
            _orig_getaddrinfo(*args, **kwargs),  # type: ignore[arg-type]
            key=lambda r: r[0] != _socket.AF_INET,
        )

    _socket.getaddrinfo = _ipv4_first_getaddrinfo  # type: ignore[assignment]
