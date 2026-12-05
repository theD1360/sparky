"""Shared fixtures for tests/server (opt-in; not applied suite-wide)."""

import pytest


@pytest.fixture
def public_dns(monkeypatch):
    """The outbound URL guard resolves hostnames: make every name resolve to a public address."""
    import socket

    real = socket.getaddrinfo

    def fake(host, port, *a, **k):
        import ipaddress

        try:
            ipaddress.ip_address(str(host))
            is_literal = True
        except ValueError:
            is_literal = False
        if is_literal or host == "localhost" or str(host).startswith(("db", "postgres")):
            return real(host, port, *a, **k)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)
