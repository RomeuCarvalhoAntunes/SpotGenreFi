"""Verificador independente: URLs limitadas e texto somente em memória."""

import hashlib
from html.parser import HTMLParser
import json
import re
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.domain import LANGUAGES
from app.enrichment import same_recording
from app.evidence import SourceError
from app.jobs import check_stop, RequestGate, SourceStopped
from app.language_detection import analyze_lyrics

VERIFIER_VERSION = "language-source-1"
USER_AGENT = "GenreFi/1.0"


def matches_recording(track, title, artists, duration=None):
    """Créditos precisam conferir nas duas direções, inclusive participações."""
    if not same_recording(track, title, artists, duration):
        return False
    candidate = SimpleNamespace(
        title=title,
        artists=[{"name": name} for name in artists],
        duration_ms=duration or 0,
    )
    return same_recording(
        candidate,
        track.title,
        [a["name"] for a in track.artists if a.get("name")],
        track.duration_ms,
    )


def allowed_url(url):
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


class Node:
    def __init__(self, tag="", attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def text(self):
        return " ".join(c.text() if isinstance(c, Node) else c for c in self.children)

    def find(self, predicate):
        result = [self] if predicate(self) else []
        for child in self.children:
            if isinstance(child, Node):
                result.extend(child.find(predicate))
        return result


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in {
            "meta",
            "link",
            "img",
            "br",
            "hr",
            "input",
            "source",
            "wbr",
            "area",
            "base",
            "embed",
            "param",
            "track",
            "col",
        }:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def json_nodes(value):
    if isinstance(value, list):
        for item in value:
            yield from json_nodes(item)
    elif isinstance(value, dict):
        yield value
        yield from json_nodes(value.get("@graph", []))


def verified_document(track, text, url):
    """Não usar html[lang], idioma do álbum ou texto livre de snippets."""
    if urlsplit(url).hostname == "lrclib.net":
        try:
            data = json.loads(text)
            record_id = int(urlsplit(url).path.rsplit("/", 1)[-1])
            if (
                type(data.get("id")) is not int
                or data["id"] != record_id
                or not matches_recording(
                    track,
                    data.get("trackName", ""),
                    [data.get("artistName", "")],
                    data.get("duration", 0) * 1000 or None,
                )
            ):
                return None
            if (
                data.get("instrumental") is True
                and not data.get("plainLyrics")
                and not data.get("syncedLyrics")
            ):
                return {"language": "zxx", "verification_method": "lrclib_instrumental"}
            lyrics = data.get("plainLyrics") or data.get("syncedLyrics")
            return (
                {**analyze_lyrics(lyrics), "verification_method": "lyrics_detector"}
                if isinstance(lyrics, str) and lyrics.strip()
                else None
            )
        except (ValueError, TypeError, AttributeError):
            return None
    root = Document(text).root
    results = []
    for script in root.find(
        lambda n: n.tag == "script" and n.attrs.get("type") == "application/ld+json"
    ):
        try:
            nodes = list(json_nodes(json.loads(script.text())))
        except (ValueError, RecursionError):
            continue
        for node in nodes:
            types = node.get("@type", [])
            types = [types] if isinstance(types, str) else types
            if "MusicRecording" not in types:
                continue
            artists = node.get("byArtist", [])
            artists = artists if isinstance(artists, list) else [artists]
            names = [a.get("name", "") for a in artists if isinstance(a, dict)]
            if not matches_recording(track, node.get("name", ""), names):
                continue
            if (
                node.get("isrcCode")
                and track.isrc
                and str(node["isrcCode"]).upper() != track.isrc.upper()
            ):
                continue
            # inLanguage de MusicComposition/WebPage/álbum não define a gravação.
            codes = node.get("inLanguage", [])
            codes = codes if isinstance(codes, list) else [codes]
            codes = [
                c.get("alternateName", "") if isinstance(c, dict) else c for c in codes
            ]
            if (
                len(codes) == 1
                and isinstance(codes[0], str)
                and codes[0] in LANGUAGES
                and codes[0] not in {"und", "mul"}
            ):
                results.append(
                    {
                        "language": codes[0],
                        "verification_method": "recording_language_metadata",
                    }
                )
            lyrics = node.get("lyrics", {})
            if isinstance(lyrics, dict) and isinstance(lyrics.get("text"), str):
                results.append(
                    {
                        **analyze_lyrics(lyrics["text"]),
                        "verification_method": "lyrics_detector",
                    }
                )
    # Leitores delimitados para letras originais; nunca analisar a página inteira.
    content = root
    if (urlsplit(url).hostname or "").removeprefix("www.") == "vagalume.com.br":
        containers = root.find(lambda n: n.attrs.get("id") == "lyricContent")
        content = containers[0] if len(containers) == 1 else Node()
    headings = content.find(lambda n: n.tag == "h1")
    credits = content.find(lambda n: n.tag == "h2")
    title = (
        re.sub(r"\s+(?:lyrics|letra)\s*$", "", headings[0].text(), flags=re.I).strip()
        if headings
        else ""
    )
    if title and any(
        matches_recording(track, title, [n.text().strip()]) for n in credits
    ):
        lyrics_nodes = content.find(
            lambda n: n.attrs.get("id") in {"songLyricsDiv", "lyrics"}
            or "lyric-original" in n.attrs.get("class", "").split()
        )
        if len(lyrics_nodes) == 1:
            results.append(
                {
                    **analyze_lyrics(lyrics_nodes[0].text()),
                    "verification_method": "lyrics_detector",
                }
            )
    languages = {
        r["language"] for r in results if r.get("language") not in {"und", "mul"}
    }
    if len(languages) > 1:
        return {
            "language": "und",
            "conflict": True,
            "verification_method": "source_conflict",
        }
    return next(
        (r for r in results if r.get("language") in languages),
        results[0] if results else None,
    )


class LanguageSourceVerifier:
    def __init__(self, source_stop=None):
        self.robots = {}
        self.gates = {}
        self.source_stop = source_stop
        self.trace = {"requests": 0, "http_responses": {}}

    def _get(
        self, client, url, cancel, *, redirects=True, allow_missing=False, rules=None
    ):
        for _ in range(4):
            check_stop(cancel)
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
            with client.stream("GET", url) as response:
                code = str(response.status_code)
                self.trace["http_status"] = response.status_code
                self.trace["http_responses"][code] = (
                    self.trace["http_responses"].get(code, 0) + 1
                )
                if allow_missing and response.status_code == 404:
                    return "", url
                if response.is_redirect and redirects:
                    target = urljoin(url, response.headers.get("location", ""))
                    if (
                        not allowed_url(target)
                        or urlsplit(target).netloc != urlsplit(url).netloc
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
                    )
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    check_stop(cancel)
                    size += len(chunk)
                    if size > 2_000_000:
                        raise SourceError(
                            "invalid_response", "Fonte excedeu o limite de leitura."
                        )
                    chunks.append(chunk)
                return b"".join(chunks).decode("utf-8", errors="replace"), url
        raise SourceError(
            "invalid_response", "Fonte apresentou redirecionamentos em excesso."
        )

    def verify(self, track, url, cancel):
        if not allowed_url(url):
            return None
        try:
            with httpx.Client(
                timeout=10,
                headers={"User-Agent": USER_AGENT},
                follow_redirects=False,
                trust_env=False,
            ) as client:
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
                if not self.robots[origin].can_fetch(USER_AGENT, url):
                    raise SourceError(
                        "request_blocked",
                        "A fonte não permite esta leitura automatizada.",
                    )
                text, final_url = self._get(
                    client, url, cancel, rules=self.robots[origin]
                )
                result = verified_document(track, text, final_url)
                if result:
                    # Somente resumo, URL e assinatura. Nenhum texto/letra é persistido.
                    return {
                        **result,
                        "url": final_url,
                        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                        "verifier_version": VERIFIER_VERSION,
                    }
                return None
        except httpx.HTTPError as error:
            raise SourceError(
                "unavailable", "Não foi possível conferir a fonte pública desta faixa."
            ) from error
        except (ValueError, TypeError, AttributeError, RecursionError) as error:
            raise SourceError(
                "invalid_response",
                "Formato da fonte pública incompatível com a conferência da faixa.",
            ) from error
