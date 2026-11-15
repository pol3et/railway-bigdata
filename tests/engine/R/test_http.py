import io

import pytest

from railway_engine.acquisition.gateway.http import (
    FetchError,
    SafeTransport,
    validate_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "https://user:pass@public.example/",
        "http://public.example:8080/",
        "https://public.example/\r\nHost:127.0.0.1",
    ],
)
def test_unsafe_urls_never_resolve(url):
    def resolver(*args):
        pytest.fail("unsafe URL reached resolver")

    with pytest.raises(FetchError):
        validate_url(url, resolver)


def test_mixed_dns_public_and_private_is_refused():
    with pytest.raises(FetchError, match="PRIVATE_ADDRESS"):
        validate_url(
            "https://public.example/", lambda h, p: ["93.184.216.34", "10.1.2.3"]
        )


def test_transport_pins_address_and_preserves_tls_host(monkeypatch):
    from railway_engine.acquisition.gateway import http

    connected = []
    sent = []
    names = []

    class Socket:
        def settimeout(self, timeout):
            assert timeout == 5

        def connect(self, address):
            connected.append(address)

        def sendall(self, data):
            sent.append(data)

        def makefile(self, *args):
            return io.BytesIO(
                b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: text/plain\r\n\r\nok"
            )

        def close(self):
            pass

    class TLS:
        def wrap_socket(self, sock, server_hostname):
            names.append(server_hostname)
            return sock

    monkeypatch.setattr(http.socket, "socket", lambda *args: Socket())
    monkeypatch.setattr(http.ssl, "create_default_context", lambda: TLS())
    with SafeTransport().request(
        "https://public.example/a",
        ["93.184.216.34"],
        "GET",
        {"User-Agent": "test"},
        None,
        5,
    ) as response:
        assert response.body.read() == b"ok"
    assert connected == [("93.184.216.34", 443)] and names == ["public.example"]
    assert b"Host: public.example" in b"".join(sent)
    assert b"Cookie:" not in b"".join(sent) and b"Authorization:" not in b"".join(sent)
