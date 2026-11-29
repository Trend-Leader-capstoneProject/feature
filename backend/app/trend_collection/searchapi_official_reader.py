"""One bounded official-content GET; never binds an operational approval."""

import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

from app.trend_collection.searchapi_official_content import (
    MAX_HTML_BYTES,
    _detail_url,
)

TIMEOUT = 5


def _fetch_html(url: str) -> bytes | None:
    """Use one public resolved IP, with TLS authenticated to the original host."""
    if not _detail_url(url):
        return None
    parts = urlsplit(url)
    host = parts.hostname
    if host is None:
        return None
    # Reject non-ASCII request targets rather than changing the evidence URL.
    if not parts.path.isascii() or any(ch.isspace() for ch in parts.path):
        return None
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection(host, timeout=TIMEOUT, context=context)
    try:
        addresses = socket.getaddrinfo(
            host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP,
        )
        ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
        if not ips or any(
            not ip.is_global or ip.is_multicast or ip.is_reserved
            or ip.is_unspecified or ip.is_loopback or ip.is_link_local
            or getattr(ip, "scope_id", None) is not None
            for ip in ips
        ):
            return None
        # Pin the connection to the checked numeric address. No proxy,
        # redirects, second DNS lookup of the host, or fallback requests.
        with socket.create_connection((str(ips[0]), 443), TIMEOUT) as raw:
            with context.wrap_socket(raw, server_hostname=host) as secured:
                connection.sock = secured
                connection.request("GET", parts.path, headers={
                    "Accept": "text/html",
                    "Accept-Encoding": "identity",
                    "User-Agent": "TrendLeader-ContentEvidence/1.0",
                })
                with connection.getresponse() as response:
                    if response.status != 200:
                        return None
                    encoding = response.getheader("Content-Encoding", "identity")
                    if encoding != "identity":
                        return None
                    media = response.getheader("Content-Type", "").split(";")[0]
                    if media.strip().lower() != "text/html":
                        return None
                    data = response.read(MAX_HTML_BYTES + 1)
                    return data if 1 <= len(data) <= MAX_HTML_BYTES else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()


class OfficialContentReader:
    """One attempt per instance, including failed network reads.

    Construct only inside an independently authorized execution role.
    Not registered with the operational role binder.
    """

    def __init__(self, *, fetch_html=None):
        self._fetch_html = _fetch_html if fetch_html is None else fetch_html
        self._used = False

    def read(self, url: str) -> bytes | None:
        if self._used or not _detail_url(url):
            return None
        self._used = True
        data = self._fetch_html(url)
        if type(data) is not bytes or not 1 <= len(data) <= MAX_HTML_BYTES:
            return None
        return data
