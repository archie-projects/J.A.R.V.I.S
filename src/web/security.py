"""SSRF-safe URL validation and public network checks for web research tools."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeUrlError(ValueError):
    """Raised when a URL fails scheme, credential, or public-address safety checks."""


def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
        return False
    if ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip(ip_obj.ipv4_mapped)
    return True


def validate_public_http_url(url: str, *, resolve_dns: bool = True) -> str:
    """Allow only public http/https URLs without embedded credentials."""
    clean = (url or "").strip()
    if not clean:
        raise UnsafeUrlError("URL must not be empty.")
    if any(ch in clean for ch in ("\r", "\n", "\x00")):
        raise UnsafeUrlError("URL contains invalid control characters.")

    parsed = urlparse(clean)
    if parsed.scheme.lower() not in ("http", "https"):
        raise UnsafeUrlError(f"Unsupported URL scheme '{parsed.scheme}'; only http/https allowed.")
    if not parsed.hostname:
        raise UnsafeUrlError("URL must include a hostname.")
    if parsed.username or parsed.password:
        raise UnsafeUrlError("URLs containing embedded credentials are not allowed.")

    host = parsed.hostname.strip().lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise UnsafeUrlError(f"Refusing local hostname '{host}'.")

    # Reject literal private/loopback/link-local IPs immediately.
    try:
        lit_ip = ipaddress.ip_address(host)
    except ValueError:
        lit_ip = None
    if lit_ip is not None:
        if not _is_public_ip(lit_ip):
            raise UnsafeUrlError(f"Refusing non-public IP address '{host}'.")
        return clean

    if resolve_dns:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except OSError as exc:
            raise UnsafeUrlError(f"Could not resolve hostname '{host}': {exc}") from exc
        if not infos:
            raise UnsafeUrlError(f"Hostname '{host}' did not resolve to any IP address.")
        for info in infos:
            addr_str = str(info[4][0])
            try:
                resolved_ip = ipaddress.ip_address(addr_str)
            except ValueError:
                continue
            if not _is_public_ip(resolved_ip):
                raise UnsafeUrlError(
                    f"Refusing hostname '{host}' because it resolves to non-public IP '{addr_str}'."
                )

    return clean
