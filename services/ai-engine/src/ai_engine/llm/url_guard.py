"""SSRF protection for user-supplied provider base URLs.

A provider URL makes the server send requests on the user's behalf, so it must not be able
to reach cloud metadata services or other internal endpoints. Policy:
- http/https only, no credentials in the URL, no fragments.
- The hostname is resolved and EVERY resulting address is checked.
- Link-local (169.254.0.0/16, fe80::/10, incl. cloud metadata), unspecified, multicast and
  reserved addresses are always refused.
- Loopback/private addresses are allowed only when `allow_private` is true (development
  default, needed for local Ollama/LM Studio).

Note: DNS can change between this check and the request (DNS rebinding). The check runs at
registration and again before each request; pinning resolved IPs is tracked for v0.18.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

Resolver = Callable[[str, int], Awaitable[list[str]]]

BLOCKED_HOSTNAMES = {"metadata.google.internal", "metadata", "instance-data"}


class UnsafeProviderUrl(ValueError):
    pass


def _check_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_private: bool) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # Order matters: link-local (incl. cloud metadata) and unspecified are refused first. Loopback is
    # checked before `is_reserved`, because Python marks IPv6 ::1 as reserved (::/8).
    if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise UnsafeProviderUrl("provider URL resolves to a forbidden address")
    if ip.is_loopback or ip.is_private:
        if not allow_private:
            raise UnsafeProviderUrl("provider URL resolves to a private address, which is not allowed here")
        return
    if ip.is_reserved:
        raise UnsafeProviderUrl("provider URL resolves to a forbidden address")


def parse(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeProviderUrl("provider URL must use http or https")
    if parts.username or parts.password:
        raise UnsafeProviderUrl("provider URL must not contain credentials; use the api_key field")
    if parts.fragment:
        raise UnsafeProviderUrl("provider URL must not contain a fragment")
    host = parts.hostname
    if not host:
        raise UnsafeProviderUrl("provider URL has no host")
    if host.lower().rstrip(".") in BLOCKED_HOSTNAMES:
        raise UnsafeProviderUrl("provider URL host is not allowed")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeProviderUrl("provider URL has an invalid port") from exc
    return parts.scheme, host, port


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def validate_provider_url(url: str, allow_private: bool, resolver: Resolver = system_resolver) -> None:
    _, host, port = parse(url)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _check_ip(literal, allow_private)
        return
    try:
        addresses = await resolver(host, port)
    except OSError as exc:
        raise UnsafeProviderUrl("provider URL host could not be resolved") from exc
    if not addresses:
        raise UnsafeProviderUrl("provider URL host could not be resolved")
    for address in addresses:
        _check_ip(ipaddress.ip_address(address), allow_private)
