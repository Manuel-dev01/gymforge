"""Download a package from a miner-chosen URL without becoming an SSRF proxy."""

from __future__ import annotations

import ipaddress
import socket
import time
from urllib.parse import urlsplit

import httpx

from gymforge.ep.spec import MAX_PACKAGE_BYTES

# Two tar headers, padding and the end-of-archive blocks on top of the payload.
MAX_TAR_BYTES = MAX_PACKAGE_BYTES + 32 * 1024
TIMEOUT_S = 20.0


class FetchError(RuntimeError):
    pass


def _public_ip(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise FetchError("dns_failure") from exc
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses or not all(a.is_global and not a.is_multicast for a in addresses):
        raise FetchError("non_public_address")
    return str(addresses[0])


def fetch_package(url: str, allow_local: bool = False, transport=None) -> bytes:
    """Return the raw tar bytes. ``allow_local`` is for localnet demos only.

    The connection goes to the vetted IP (Host and SNI keep the name), so a DNS
    answer that changes after the check cannot redirect us. Redirects are refused.
    """
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError as exc:
        raise FetchError("bad_url") from exc
    if not host or parts.username or parts.password:
        raise FetchError("bad_url")
    if not url.isascii() or not url.isprintable():  # urlsplit drops tabs and newlines, httpx refuses the rest
        raise FetchError("bad_url")
    if parts.scheme != "https" and not (allow_local and parts.scheme == "http"):
        raise FetchError("https_required")
    port = port or (443 if parts.scheme == "https" else 80)
    if allow_local:
        target, headers, ext = url, {}, {}
    else:
        ip = _public_ip(host, port)
        netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
        target = parts._replace(netloc=netloc, fragment="").geturl()
        headers = {"Host": host if port == 443 else f"{host}:{port}"}
        ext = {"sni_hostname": host}
    deadline = time.monotonic() + TIMEOUT_S
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False, transport=transport) as c:
            headers["Accept-Encoding"] = "identity"
            with c.stream("GET", target, headers=headers, extensions=ext) as resp:
                if resp.status_code != 200:
                    raise FetchError(f"http_{resp.status_code}")
                body = bytearray()
                for chunk in resp.iter_raw():
                    body += chunk
                    if len(body) > MAX_TAR_BYTES:
                        raise FetchError("too_large")
                    if time.monotonic() > deadline:
                        raise FetchError("too_slow")
                return bytes(body)
    except FetchError:
        raise
    except Exception as exc:  # the URL is a stranger's: whatever it provokes is a failed download, never ours
        raise FetchError(f"transport:{type(exc).__name__}") from exc
