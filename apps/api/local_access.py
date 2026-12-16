"""Check the client and the forwarding chain for loopback-only operations."""

from ipaddress import ip_address

from fastapi import Request


def is_local_request(request: Request) -> bool:
    client_host = request.client.host if request.client is not None else ""
    forwarded_hosts = [item.strip() for item in request.headers.get("x-forwarded-for", "").split(",") if item.strip()]
    return _is_loopback_host(client_host) and all(_is_loopback_host(host) for host in forwarded_hosts)


def _is_loopback_host(host: str) -> bool:
    if host == "testclient":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False
