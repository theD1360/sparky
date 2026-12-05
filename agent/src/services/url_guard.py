"""Outbound URL guard (SSRF) for user- and admin-supplied MCP server URLs.

A URL passes when it is http(s), carries no credentials, and its host resolves only to
globally routable addresses. IPv4 embedded in IPv6 (mapped, NAT64, 6to4) is unwrapped and
checked as IPv4. Local MCP servers can be allowed one by one with
``SPARKY_MCP_ALLOWED_HOSTS`` (``host:port`` entries). Link-local and cloud-metadata
targets can never be allowed.

The name is resolved again when a connection is made, so this narrows but does not close
the DNS-rebinding window (see ``docs/core/mcp_server.md``).
"""

from __future__ import annotations

import asyncio
import functools
import ipaddress
import logging
import os
import re
import socket
from typing import Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

ALLOWED_HOSTS_ENV = "SPARKY_MCP_ALLOWED_HOSTS"
RETIRED_FLAG_ENV = "SPARKY_MCP_ALLOW_PRIVATE_URLS"
RESOLVE_TIMEOUT_S = 5.0

_METADATA_HOSTS = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
        "metadata.azure.internal",
        "metadata.tencentyun.com",
    }
)
_NEVER_ALLOW_NETS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "169.254.0.0/16",  # link-local, includes 169.254.169.254
        "fe80::/10",
        "fd00:ec2::254/128",  # AWS IPv6 metadata
        "100.100.100.200/32",  # Alibaba metadata
    )
)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_SIXTOFOUR = ipaddress.ip_network("2002::/16")
# Labels of the shorthand IPv4 forms inet_aton accepts: 2130706433, 0x7f000001, 0177, ...
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|[0-9]+)$", re.IGNORECASE)

# Same defaults as mcp.shared._httpx_utils.create_mcp_http_client (30s; 300s SSE read).
try:
    from mcp.shared._httpx_utils import (
        MCP_DEFAULT_SSE_READ_TIMEOUT as _MCP_DEFAULT_SSE_READ_TIMEOUT,
        MCP_DEFAULT_TIMEOUT as _MCP_DEFAULT_TIMEOUT,
    )
except ImportError:  # pragma: no cover
    _MCP_DEFAULT_TIMEOUT, _MCP_DEFAULT_SSE_READ_TIMEOUT = 30.0, 300.0

_warned_retired_flag = False

_BAD_URL = "The url is not valid"
_BAD_SCHEME = "The url must be an http or https URL"
# One message for "unresolvable" and "private/internal": distinct text would let a caller
# probe which internal hostnames exist. The specific reason is logged server-side only.
_DENIED = "URL is not allowed: the host must be a publicly reachable http(s) address"
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _warn_retired_flag() -> None:
    global _warned_retired_flag
    if _warned_retired_flag or not (os.getenv(RETIRED_FLAG_ENV) or "").strip():
        return
    _warned_retired_flag = True
    logger.warning(
        "%s is no longer supported and is ignored; list the specific local MCP servers "
        "in %s as comma-separated host:port entries instead",
        RETIRED_FLAG_ENV,
        ALLOWED_HOSTS_ENV,
    )


def _norm_host(host: str) -> str:
    return host.strip().lower().rstrip(".")


def _allowlist() -> Set[Tuple[str, int]]:
    """Parsed ``SPARKY_MCP_ALLOWED_HOSTS``; each distinct raw value is parsed (and warned about) once."""
    return _parse_allowlist(os.getenv(ALLOWED_HOSTS_ENV) or "")


@functools.lru_cache(maxsize=16)
def _parse_allowlist(raw_env: str) -> Set[Tuple[str, int]]:
    out: Set[Tuple[str, int]] = set()
    for raw in raw_env.split(","):
        entry = raw.strip()
        if not entry:
            continue
        try:
            parsed = urlparse("//" + entry)
            host, port = parsed.hostname, parsed.port
        except ValueError:
            host = port = None
        if not host or port is None:
            logger.warning("%s: ignoring entry without host:port", ALLOWED_HOSTS_ENV)
            continue
        host = _norm_host(host)
        if host in _METADATA_HOSTS:
            logger.warning("%s: metadata hosts cannot be allowed; entry ignored", ALLOWED_HOSTS_ENV)
            continue
        out.add((host, port))
    return out


def _embedded_v4(ip: "ipaddress._BaseAddress") -> Optional[ipaddress.IPv4Address]:
    if not isinstance(ip, ipaddress.IPv6Address):
        return None
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _SIXTOFOUR:
        return ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF)
    return None


def _candidates(ip: "ipaddress._BaseAddress") -> List["ipaddress._BaseAddress"]:
    inner = _embedded_v4(ip)
    return [ip] if inner is None else [ip, inner]


def _never_allowlistable(ip: "ipaddress._BaseAddress") -> bool:
    return any(
        c.version == n.version and c in n for c in _candidates(ip) for n in _NEVER_ALLOW_NETS
    ) or any(getattr(c, "is_link_local", False) for c in _candidates(ip))


def _is_non_global(ip: "ipaddress._BaseAddress") -> bool:
    return any(
        not c.is_global
        or c.is_multicast
        or c.is_reserved
        or c.is_unspecified
        or c.is_loopback
        or c.is_private
        or c.is_link_local
        for c in _candidates(ip)
    )


def _parse(url: str) -> Tuple[str, str, int]:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(_BAD_URL)
    try:
        parsed = urlparse(url.strip())
        host = parsed.hostname
        port = parsed.port
        scheme = parsed.scheme.lower()
        has_userinfo = parsed.username is not None or parsed.password is not None
    except ValueError:
        raise ValueError(_BAD_URL) from None
    if scheme not in _DEFAULT_PORTS or not host:
        raise ValueError(_BAD_SCHEME)
    if has_userinfo or "@" in parsed.netloc:
        raise ValueError("The url must not contain credentials")
    host = _norm_host(host)
    if not host:
        raise ValueError(_BAD_SCHEME)
    try:
        ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        # Not a canonical IP literal. Shorthand IPv4 (decimal, hex, octal, short) is
        # refused outright instead of trusting each resolver's reading of it.
        if all(_NUMERIC_LABEL.match(label) for label in host.split(".")):
            logger.info("Outbound URL denied for %s (shorthand IPv4 literal)", host)
            raise ValueError(_DENIED) from None
    return scheme, host, port or _DEFAULT_PORTS[scheme]


def _deny(host: str, port: int, reason: str) -> ValueError:
    logger.info("Outbound URL denied for %s:%s (%s)", host, port, reason)
    return ValueError(_DENIED)


def _check(host: str, port: int, infos: Iterable[tuple]) -> None:
    addrs = []
    for info in infos:
        try:
            addrs.append(ipaddress.ip_address(str(info[4][0]).split("%")[0]))
        except (ValueError, IndexError, TypeError):
            raise _deny(host, port, "unusable resolver answer") from None
    if not addrs:
        raise _deny(host, port, "no addresses")
    allowed = host not in _METADATA_HOSTS and (host, port) in _allowlist()
    for ip in addrs:
        if _never_allowlistable(ip):
            raise _deny(host, port, "link-local or metadata address")
        if _is_non_global(ip) and not allowed:
            raise _deny(host, port, "private or internal address")


def _prepare(url: str) -> Tuple[str, str, int]:
    _warn_retired_flag()
    scheme, host, port = _parse(url)
    if host in _METADATA_HOSTS:
        raise _deny(host, port, "metadata host")
    return scheme, host, port


def validate_outbound_url(url: str) -> str:
    """Return the url (stripped) when it is safe to contact, else raise ``ValueError``.

    Blocking: resolves with ``socket.getaddrinfo``. Async code uses
    :func:`avalidate_outbound_url`.
    """
    _, host, port = _prepare(url)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise _deny(host, port, "could not be resolved") from None
    _check(host, port, infos)
    return url.strip()


async def avalidate_outbound_url(url: str) -> str:
    """:func:`validate_outbound_url` without blocking the event loop."""
    _, host, port = _prepare(url)
    try:
        infos = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM),
            RESOLVE_TIMEOUT_S,
        )
    except (OSError, UnicodeError, asyncio.TimeoutError):
        raise _deny(host, port, "could not be resolved") from None
    _check(host, port, infos)
    return url.strip()


def safe_url_label(url: object) -> str:
    """``scheme://host[:port]`` of a url for logs: no userinfo, path or query string."""
    try:
        parsed = urlparse(str(url or ""))
        host = parsed.hostname or "?"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme or '?'}://{host}{port}"
    except ValueError:
        return "<invalid url>"


def no_redirect_httpx_client_factory(
    headers: Optional[dict] = None,
    timeout: Optional[httpx.Timeout] = None,
    auth: Optional[httpx.Auth] = None,
) -> httpx.AsyncClient:
    """httpx client for MCP HTTP transports that never follows redirects on its own.

    Matches the ``httpx_client_factory`` connection option of langchain-mcp-adapters. A
    redirect cannot send the request (and its bearer token) to an unchecked host.
    """
    if timeout is None:
        timeout = httpx.Timeout(_MCP_DEFAULT_TIMEOUT, read=_MCP_DEFAULT_SSE_READ_TIMEOUT)
    kwargs: dict = {"follow_redirects": False, "timeout": timeout}
    if headers is not None:
        kwargs["headers"] = headers
    if auth is not None:
        kwargs["auth"] = auth
    return httpx.AsyncClient(**kwargs)
