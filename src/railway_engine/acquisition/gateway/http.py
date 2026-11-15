import http.client
import ipaddress
import socket
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit


class FetchError(RuntimeError):
    def __init__(self, code, *, retry_after_s=None):
        self.code, self.retry_after_s = code, retry_after_s
        super().__init__(code)


@dataclass
class Response:
    status: int
    headers: dict
    body: object


def resolve(host, port):
    return list(
        dict.fromkeys(
            x[4][0] for x in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        )
    )


def validate_url(url, resolver=resolve):
    if (
        not isinstance(url, str)
        or len(url) > 8192
        or any(ord(c) <= 32 or ord(c) == 127 for c in url)
        or "\\" in url
    ):
        raise FetchError("INVALID_URL")
    try:
        p = urlsplit(url)
        if (
            p.scheme not in ("http", "https")
            or not p.hostname
            or p.username is not None
            or p.password is not None
        ):
            raise FetchError("INVALID_URL")
        if p.port not in (None, 80, 443):
            raise FetchError("INVALID_URL")
        host = p.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        port = p.port or (443 if p.scheme == "https" else 80)
        try:
            addresses = [str(ipaddress.ip_address(host))]
        except ValueError:
            addresses = resolver(host, port)
        if not addresses:
            raise FetchError("DNS_FAILED")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if (
                not ip.is_global
                or ip.is_multicast
                or getattr(ip, "ipv4_mapped", None) is not None
            ):
                raise FetchError("PRIVATE_ADDRESS")
        host_display = f"[{host}]" if ":" in host else host
        netloc = host_display + (f":{p.port}" if p.port is not None else "")
        return (
            urlunsplit((p.scheme, netloc, p.path or "/", p.query, "")),
            host,
            port,
            addresses,
        )
    except (ValueError, UnicodeError) as e:
        raise FetchError("INVALID_URL") from e
    except OSError as e:
        raise FetchError("DNS_FAILED") from e


class SafeTransport:
    """Connect to a checked numeric address; TLS still verifies the original host."""

    @contextmanager
    def request(self, url, addresses, method, headers, body, timeout):
        p = urlsplit(url)
        port = p.port or (443 if p.scheme == "https" else 80)
        conn = http.client.HTTPConnection(p.hostname, port, timeout=timeout)
        sock = None
        try:
            ip = ipaddress.ip_address(addresses[0])
            sock = socket.socket(
                socket.AF_INET6 if ip.version == 6 else socket.AF_INET,
                socket.SOCK_STREAM,
            )
            sock.settimeout(timeout)
            sock.connect((str(ip), port))  # numeric: no second DNS lookup
            if p.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(
                    sock, server_hostname=p.hostname
                )
            conn.sock = sock
            target = urlunsplit(("", "", p.path or "/", p.query, ""))
            conn.request(
                method, target, body=body, headers=dict(headers, Host=p.netloc)
            )
            response = conn.getresponse()
            yield Response(
                response.status,
                {k.lower(): v for k, v in response.getheaders()},
                response,
            )
        finally:
            conn.close()
            if sock is not None:
                sock.close()
