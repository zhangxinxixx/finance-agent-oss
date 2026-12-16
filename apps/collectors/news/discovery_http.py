"""Direct HTTP for discovery hosts when the system resolver returns an unusable address.

The local resolver has answered news.google.com and api.gdeltproject.org from
28.0.0.0/8. Those addresses accept a TCP connection and then reset TLS, so both
the direct attempt and the HTTP proxy — which resolves the same name — fail
before any feed bytes arrive. A public A record is pinned for the TCP
connection. TLS still uses the original hostname, and certificate verification
stays on.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any
from urllib.request import getproxies, proxy_bypass

import httpcore
import httpx

_REAL_CLIENT = httpx.Client
_DOH_URL = "https://1.1.1.1/dns-query"
_SINK_NETWORKS = (
    ipaddress.ip_network("28.0.0.0/8"),
    ipaddress.ip_network("198.18.0.0/15"),
)
_PIN_CACHE: dict[str, tuple[float, str]] = {}


def open_discovery_client(
    httpx_module: Any,
    *,
    hosts: tuple[str, ...],
    timeout: float | httpx.Timeout,
    headers: dict[str, str],
    trust_env: bool,
    proxy: str | None,
) -> Any:
    """Return a context manager. Injected clients and explicit proxies stay unchanged."""

    kwargs: dict[str, Any] = {"timeout": timeout, "headers": headers, "trust_env": trust_env}
    if proxy:
        kwargs["proxy"] = proxy
    env_routes = getproxies() if trust_env else {}
    env_proxy = (env_routes.get("https") or env_routes.get("all")) and any(not proxy_bypass(host) for host in hosts)
    if proxy or env_proxy or httpx_module.Client is not _REAL_CLIENT:
        return httpx_module.Client(**kwargs)
    pins = public_address_pins(hosts)
    if not pins:
        return httpx_module.Client(**kwargs)
    return _REAL_CLIENT(transport=_PinnedTransport(pins, trust_env=trust_env), **kwargs)


def public_address_pins(hosts: tuple[str, ...]) -> dict[str, str]:
    pins: dict[str, str] = {}
    for host in hosts:
        if not _system_answers_unusable(host):
            continue
        address = _doh_address(host)
        if address and not _address_unusable(address):
            pins[host] = address
    return pins


def _system_answers_unusable(host: str) -> bool:
    try:
        answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return True
    addresses = []
    for answer in answers:
        try:
            addresses.append(ipaddress.ip_address(answer[4][0]))
        except ValueError:
            continue
    return not addresses or all(_address_unusable(ip) for ip in addresses)


def _address_unusable(address: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    try:
        ip = address if isinstance(address, (ipaddress.IPv4Address, ipaddress.IPv6Address)) else ipaddress.ip_address(address)
    except ValueError:
        return True
    if not ip.is_global:
        return True
    return any(ip.version == network.version and ip in network for network in _SINK_NETWORKS)


def _doh_address(host: str) -> str | None:
    now = time.monotonic()
    cached = _PIN_CACHE.get(host)
    if cached and cached[0] > now:
        return cached[1]
    address, ttl = _query_doh(host)
    if address is None:
        return None
    _PIN_CACHE[host] = (now + min(max(ttl, 30), 300), address)
    return address


def _query_doh(host: str) -> tuple[str | None, int]:
    try:
        with _REAL_CLIENT(timeout=5.0, trust_env=False, headers={"accept": "application/dns-json"}) as client:
            response = client.get(_DOH_URL, params={"name": host, "type": "A"})
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None, 0
    ttl = 60
    for answer in payload.get("Answer") or []:
        if not isinstance(answer, dict) or answer.get("type") != 1:
            continue
        data = str(answer.get("data") or "")
        if _address_unusable(data):
            continue
        try:
            ttl = int(answer.get("TTL") or ttl)
        except (TypeError, ValueError):
            ttl = 60
        return data, ttl
    return None, 0


class _PinnedBackend(httpcore.SyncBackend):
    def __init__(self, pins: dict[str, str]) -> None:
        self._pins = dict(pins)

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        return super().connect_tcp(
            self._pins.get(host, host),
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class _PinnedTransport(httpx.HTTPTransport):
    def __init__(self, pins: dict[str, str], *, trust_env: bool) -> None:
        super().__init__(trust_env=trust_env, retries=0)
        self._pool._network_backend = _PinnedBackend(pins)
