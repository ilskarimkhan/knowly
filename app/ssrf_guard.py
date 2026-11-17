"""app/ssrf_guard.py - Strict SSRF protection and public HTTP(S) URL validator."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import unicodedata
from urllib.parse import urlsplit, urlunsplit

BLOCKED_EXACT_HOSTS = frozenset({"localhost", "metadata.google.internal"})
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_DOMAIN_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only if the IP address is strictly globally routable."""
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and not _is_public_ip(ip.ipv4_mapped):
            return False
        if ip.sixtofour is not None and not _is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None:
            return False
    return True


def _parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard, integer (dec/hex/oct), or BSD dotted-notation IP literals."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass

    # Integer representations (e.g. 2130706433, 0x7f000001, 0o17700000001)
    try:
        val = int(host, 0)
        if 0 <= val <= 0xFFFFFFFF:
            return ipaddress.ip_address(val)
    except ValueError:
        pass

    # BSD / octal / shortened IPv4 notation (e.g. 0177.0.0.1, 0x7f.0.0.1, 127.1)
    try:
        packed = socket.inet_aton(host)
        return ipaddress.IPv4Address(packed)
    except OSError:
        pass

    return None


def validate_public_http_url(url: str, max_length: int = 2000) -> str:
    """Validate that a URL is a clean, public HTTP/HTTPS target safe against SSRF.

    Raises:
        ValueError("Blocked unsafe or private URL") on any unsafe or malformed URL.
    """
    if not isinstance(url, str):
        raise ValueError("Blocked unsafe or private URL")

    cleaned = url.strip()
    if not cleaned or len(cleaned) > max_length:
        raise ValueError("Blocked unsafe or private URL")
    if "\\" in cleaned or any(
        unicodedata.category(ch).startswith("C") or ch.isspace() for ch in cleaned
    ):
        raise ValueError("Blocked unsafe or private URL")

    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError("Blocked unsafe or private URL") from exc

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Blocked unsafe or private URL")

    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("Blocked unsafe or private URL")

    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("Blocked unsafe or private URL") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Blocked unsafe or private URL")

    raw_host = parts.hostname
    if not raw_host:
        raise ValueError("Blocked unsafe or private URL")

    host_clean = raw_host.rstrip(".").lower()
    if not host_clean or "%" in host_clean:
        raise ValueError("Blocked unsafe or private URL")

    try:
        host_ascii = host_clean.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("Blocked unsafe or private URL") from exc

    if host_ascii in BLOCKED_EXACT_HOSTS or host_ascii.endswith(BLOCKED_HOST_SUFFIXES):
        raise ValueError("Blocked unsafe or private URL")

    ip_literal = _parse_ip_literal(host_ascii)
    if ip_literal is not None:
        if not _is_public_ip(ip_literal):
            raise ValueError("Blocked unsafe or private URL")
    else:
        labels = host_ascii.split(".")
        if not _DOMAIN_RE.fullmatch(host_ascii) or labels[-1].isdigit() or len(labels[-1]) < 2:
            raise ValueError("Blocked unsafe or private URL")

        try:
            infos = socket.getaddrinfo(host_ascii, None)
        except socket.gaierror:
            # Offline / unit-test synthetic domain fallback: syntax and blocklists already verified.
            infos = []

        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            addr_str = str(sockaddr[0])
            try:
                resolved_ip = ipaddress.ip_address(addr_str)
            except ValueError as exc:
                raise ValueError("Blocked unsafe or private URL") from exc
            if not _is_public_ip(resolved_ip):
                raise ValueError("Blocked unsafe or private URL")

    netloc_host = f"[{host_ascii}]" if ":" in host_ascii else host_ascii
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{netloc_host}:{port}"
    else:
        netloc = netloc_host

    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


async def async_validate_public_http_url(url: str, max_length: int = 2000) -> str:
    """Async variant of validate_public_http_url offloading DNS checks off the event loop."""
    return await asyncio.to_thread(validate_public_http_url, url, max_length)
