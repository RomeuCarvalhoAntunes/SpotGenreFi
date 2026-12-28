"""Fontes públicas verificadas; letras permanecem somente em memória."""

import hashlib
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
import re

import httpx

from app.evidence import SourceError
from app.jobs import check_stop, RequestGate, SourceStopped
from app.lyric_identity import matches_recording
from app.lyric_document import Document, Node, json_nodes, verified_document
from app.public_lyric_urls import public_lyric_url, pinned_request
from app.retry import retry_after_seconds

VERIFIER_VERSION = "language-source-2"
USER_AGENT = "GenreFi/1.0"


def allowed_url(url, broad=False):
    if broad:
        return public_lyric_url(url)
    try:
        part = urlsplit(url)
        host = (part.hostname or "").removeprefix("www.")
        patterns = {
            "lrclib.net": r"/api/get/[1-9][0-9]*",
            "letras.mus.br": r"/[a-zA-Z0-9-]+/[a-zA-Z0-9-]+/?",
            "vagalume.com.br": r"/[a-zA-Z0-9-]+/[a-zA-Z0-9-]+\.html",
            "songlyrics.com": r"/[a-zA-Z0-9-]+/[a-zA-Z0-9-]+-lyrics/?",
        }
        return bool(
            part.scheme == "https"
            and not part.username
            and not part.password
            and part.port in {None, 443}
            and not part.query
            and not part.fragment
            and host in patterns
            and re.fullmatch(patterns[host], part.path)
            and not re.search(
                r"(?:traducao|translation|traduccion|significado)", part.path, re.I
            )
            and not any(c.isspace() or ord(c) < 32 for c in url)
        )
    except (ValueError, TypeError):
        return False


class LanguageSourceVerifier:
    def __init__(self, source_stop=None, *, broad=False, relaxed=False, extractor=None):
        self.robots = {}
        self.gates = {}
        self.source_stop = source_stop
        self.broad, self.relaxed, self.extractor = broad, relaxed, extractor
        self.trace = {"requests": 0, "http_responses": {}}

    def allows(self, url):
        return allowed_url(url, broad=self.broad)

    def _rules_for(self, client, url, cancel):
        origin = "https://" + urlsplit(url).netloc
        if origin not in self.robots:
            text, _ = self._get(
                client,
                origin + "/robots.txt",
                cancel,
                redirects=False,
                allow_missing=True,
            )
            rules = RobotFileParser()
            rules.parse(text.splitlines())
            self.robots[origin] = rules
            self.gates[origin] = RequestGate(
                max(0.5, rules.crawl_delay(USER_AGENT) or 0)
            )
        return self.robots[origin]

    def _get(
        self, client, url, cancel, *, redirects=True, allow_missing=False, rules=None
    ):
        for _ in range(4):
            check_stop(cancel)
            if self.broad and rules is not None:
                rules = self._rules_for(client, url, cancel)
            if self.source_stop and self.source_stop.is_set():
                raise SourceStopped()
            if rules and not rules.can_fetch(USER_AGENT, url):
                raise SourceError(
                    "request_blocked", "A fonte não permite esta leitura automatizada."
                )
            gate = self.gates.get("https://" + urlsplit(url).netloc)
            if gate:
                gate.wait(cancel, self.source_stop)
            self.trace["requests"] += 1
            request_url, headers, extensions = (
                pinned_request(url) if self.broad else (url, {}, {})
            )
            client.cookies.clear()
            with client.stream(
                "GET", request_url, headers=headers, extensions=extensions
            ) as response:
                code = str(response.status_code)
                self.trace["http_status"] = response.status_code
                self.trace["http_responses"][code] = (
                    self.trace["http_responses"].get(code, 0) + 1
                )
                if allow_missing and response.status_code == 404:
                    return "", url
                if response.is_redirect and redirects:
                    target = urljoin(url, response.headers.get("location", ""))
                    if not self.allows(target) or (
                        not self.broad
                        and urlsplit(target).netloc != urlsplit(url).netloc
                    ):
                        raise SourceError(
                            "invalid_response",
                            "Redirecionamento fora das fontes permitidas.",
                        )
                    url = target
                    continue
                if response.status_code != 200:
                    raise SourceError(
                        (
                            "request_blocked"
                            if response.status_code in {401, 403, 429}
                            else "unavailable"
                        ),
                        "Fonte pública não disponibilizou o conteúdo para conferência.",
                        http_status=response.status_code,
                        retry_after=retry_after_seconds(
                            response.headers.get("Retry-After")
                        ),
                    )
                chunks, size = [], 0
                media_type = response.headers.get("content-type", "").split(";", 1)[0]
                if media_type and media_type not in {
                    "text/html",
                    "text/plain",
                    "application/json",
                    "application/ld+json",
                    "application/xhtml+xml",
                }:
                    raise SourceError(
                        "invalid_response",
                        "A fonte não forneceu texto de letra ou metadados; áudio e vídeo não são utilizados.",
                    )
                for chunk in response.iter_bytes():
                    check_stop(cancel)
                    size += len(chunk)
                    if size > 2_000_000:
                        raise SourceError(
                            "invalid_response", "Fonte excedeu o limite de leitura."
                        )
                    chunks.append(chunk)
                return (
                    b"".join(chunks).decode(
                        response.encoding or "utf-8", errors="replace"
                    ),
                    url,
                )
        raise SourceError(
            "invalid_response", "Fonte apresentou redirecionamentos em excesso."
        )

    def verify(self, track, url, cancel):
        if not self.allows(url):
            return None
        try:
            with httpx.Client(
                timeout=10,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=False,
                trust_env=False,
                limits=(
                    httpx.Limits(max_keepalive_connections=0)
                    if self.broad
                    else httpx.Limits()
                ),
            ) as client:
                rules = self._rules_for(client, url, cancel)
                if not rules.can_fetch(USER_AGENT, url):
                    raise SourceError(
                        "request_blocked",
                        "A fonte não permite esta leitura automatizada.",
                    )
                text, final_url = self._get(client, url, cancel, rules=rules)
                result = verified_document(
                    track,
                    text,
                    final_url,
                    relaxed=self.relaxed,
                    extractor=self.extractor,
                )
                if result:
                    # Somente resumo, URL e assinatura. Nenhum texto/letra é persistido.
                    return {
                        **result,
                        "url": final_url,
                        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                        "verifier_version": VERIFIER_VERSION,
                    }
                return None
        except SourceError:
            raise
        except httpx.HTTPError as error:
            raise SourceError(
                "unavailable", "Não foi possível conferir a fonte pública desta faixa."
            ) from error
        except (ValueError, TypeError, AttributeError, RecursionError) as error:
            raise SourceError(
                "invalid_response",
                "Formato da fonte pública incompatível com a conferência da faixa.",
            ) from error
