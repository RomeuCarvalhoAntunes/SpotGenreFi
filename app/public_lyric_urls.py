"""Endereços públicos para letras, com resolução fixada por requisição."""

import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit, unquote

from app.evidence import SourceError


def public_lyric_url(url):
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if (
            parts.scheme != "https"
            or parts.username
            or parts.password
            or parts.port not in {None, 443}
            or not host
            or "." not in host
            or len(url) > 2000
            or any(c.isspace() or ord(c) < 32 for c in url)
        ):
            return False
        if host == "localhost" or host.endswith(
            (".localhost", ".local", ".internal", ".test", ".invalid")
        ):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        if host == "musixmatch.com" or host.endswith(".musixmatch.com"):
            return False
        # Resultados de busca e páginas de tradução não são a letra original.
        if host.removeprefix("www.").startswith(("google.", "bing.", "duckduckgo.")):
            return False
        if any(
            marker in unquote(parts.path + "?" + parts.query).lower()
            for marker in ("traducao", "translation", "traduccion", "translate=")
        ):
            return False
        return True
    except (ValueError, TypeError, UnicodeError):
        return False


def pinned_request(url):
    """O HTTP conecta ao IP já conferido e verifica TLS para o domínio original."""
    parts = urlsplit(url)
    host = (parts.hostname or "").encode("idna").decode("ascii")
    try:
        addresses = {
            row[4][0] for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        }
        if not addresses or any(
            not ipaddress.ip_address(address).is_global for address in addresses
        ):
            raise SourceError(
                "invalid_response",
                "O endereço não aponta exclusivamente para servidores públicos.",
            )
        address = sorted(addresses, key=lambda value: (":" in value, value))[0]
    except OSError as error:
        raise SourceError(
            "unavailable", "Não foi possível localizar o servidor público da fonte."
        ) from error
    netloc = f"[{address}]" if ":" in address else address
    return (
        urlunsplit(("https", netloc, parts.path or "/", parts.query, "")),
        {"Host": host},
        {"sni_hostname": host},
    )
