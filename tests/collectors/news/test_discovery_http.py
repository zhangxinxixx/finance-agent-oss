import ipaddress
from types import SimpleNamespace

import httpcore
import httpx
import pytest

from apps.collectors.news import discovery_http
from apps.collectors.news.discovery_http import open_discovery_client, public_address_pins


def test_usable_system_address_is_not_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        discovery_http,
        "_system_answers_unusable",
        lambda host: False,
    )

    def forbidden(host: str) -> str:
        raise AssertionError(host)

    monkeypatch.setattr(discovery_http, "_doh_address", forbidden)
    assert public_address_pins(("news.google.com",)) == {}


def test_sink_address_is_replaced_by_the_public_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery_http, "_system_answers_unusable", lambda host: host == "news.google.com")
    monkeypatch.setattr(discovery_http, "_doh_address", lambda host: "142.251.210.142")
    assert public_address_pins(("news.google.com", "api.gdeltproject.org")) == {
        "news.google.com": "142.251.210.142",
    }


def test_injected_client_does_not_resolve_or_download(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery_http, "_system_answers_unusable", lambda host: True)

    def forbidden(host: str) -> str:
        raise AssertionError(host)

    monkeypatch.setattr(discovery_http, "_doh_address", forbidden)

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
            return None

    with open_discovery_client(
        SimpleNamespace(Client=FakeClient),
        hosts=("news.google.com",),
        timeout=3.5,
        headers={"User-Agent": "finance-agent/0.1"},
        trust_env=True,
        proxy=None,
    ) as client:
        assert isinstance(client, FakeClient)
        assert client.kwargs == {
            "timeout": 3.5,
            "headers": {"User-Agent": "finance-agent/0.1"},
            "trust_env": True,
        }


def test_explicit_proxy_keeps_the_proxy_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discovery_http, "_system_answers_unusable", lambda host: True)

    def forbidden(host: str) -> str:
        raise AssertionError(host)

    monkeypatch.setattr(discovery_http, "_doh_address", forbidden)
    with open_discovery_client(
        httpx,
        hosts=("news.google.com",),
        timeout=1,
        headers={"User-Agent": "finance-agent/0.1"},
        trust_env=False,
        proxy="http://127.0.0.1:7890",
    ) as client:
        mount = next(iter(client._mounts.values()))
        assert bytes(mount._pool._proxy_url) == b"http://127.0.0.1:7890/"


def test_env_https_proxy_keeps_its_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:8088")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setattr(discovery_http, "public_address_pins", lambda *_: pytest.fail("proxy chooses the route"))
    with open_discovery_client(httpx, hosts=("news.google.com",), timeout=2, headers={}, trust_env=True, proxy=None):
        pass


def test_pinned_connection_uses_the_public_address(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fail_connection(address, timeout, source_address=None):  # noqa: ANN001
        captured["address"] = address
        raise OSError("stop before tls")

    monkeypatch.setattr(httpcore._backends.sync.socket, "create_connection", fail_connection)
    backend = discovery_http._PinnedBackend({"news.google.com": "142.251.210.142"})
    with pytest.raises(httpcore.ConnectError):
        backend.connect_tcp("news.google.com", 443, timeout=1)
    assert captured["address"] == ("142.251.210.142", 443)


def test_documented_sink_ranges_are_unusable() -> None:
    assert discovery_http._address_unusable(ipaddress.ip_address("28.0.1.55"))
    assert discovery_http._address_unusable(ipaddress.ip_address("198.18.0.1"))
    assert not discovery_http._address_unusable("142.251.210.142")
