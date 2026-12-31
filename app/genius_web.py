"""Genius por scraping de texto: letras somente em memória, sem carregar mídia."""

import hashlib
import json
import re
from urllib.parse import urlsplit

import httpx

from app.evidence import SourceError, fresh
from app.genius_language import lookup, completed as api_completed, source_identity
from app.jobs import SourceStopped, check_stop
from app.language_detection import analyze_lyrics
from app.language_llm_sources import LanguageSourceVerifier, USER_AGENT
from app.lyric_document import Document, Node, language_code
from app.lyric_identity import song_title
from app.retry import register_failure, retry_delay
from app.track_data import recording_key

PROVIDER = "genius_web"
VERSION = "genius-scraping-1"


def allowed_page(url, *, robots=False):
    try:
        p = urlsplit(url)
        return bool(
            p.scheme == "https"
            and p.hostname == "genius.com"
            and not p.username
            and not p.password
            and p.port in {None, 443}
            and not p.query
            and not p.fragment
            and len(url) <= 2000
            and not any(c.isspace() or ord(c) < 32 for c in url)
            and (
                p.path == "/robots.txt"
                if robots
                else re.fullmatch(r"/[A-Za-z0-9%_'-]+-lyrics", p.path)
            )
        )
    except (TypeError, ValueError):
        return False


def completed(track, evidence):
    return bool(
        evidence
        and fresh(evidence, track=track)
        and evidence.payload.get("_identity") == recording_key(track)
        and evidence.payload.get("genius_web_version") == VERSION
    )


def decode_single_quoted_json(literal):
    """Converte a string JS em string JSON, sem avaliar código ou escapes JS extras."""
    escaped, index = [], 1
    while index < len(literal) - 1:
        char = literal[index]
        if char == "\\":
            following = literal[index + 1]
            escaped.append("'" if following == "'" else char + following)
            index += 2
        else:
            escaped.append('\\"' if char == '"' else char)
            index += 1
    return json.loads('"' + "".join(escaped) + '"')


def embedded_json(script):
    """Decodifica JSON ou a string de JSON.parse; nunca executa JavaScript."""
    try:
        yield json.loads(script)
        return
    except (ValueError, RecursionError):
        pass
    start = script.find("JSON.parse(")
    if start < 0 or "__PRELOADED_STATE__" not in script[:start]:
        return
    start += len("JSON.parse(")
    while start < len(script) and script[start].isspace():
        start += 1
    if start >= len(script) or script[start] not in {"'", '"'}:
        return
    quote, index = script[start], start + 1
    while index < len(script):
        if script[index] == "\\":
            index += 2
            continue
        if script[index] == quote:
            try:
                literal = script[start : index + 1]
                text = (
                    json.loads(literal)
                    if quote == '"'
                    else decode_single_quoted_json(literal)
                )
                if isinstance(text, str):
                    yield json.loads(text)
            except (ValueError, SyntaxError, RecursionError):
                pass
            return
        index += 1


def dictionaries(value):
    pending, count = [value], 0
    while pending:
        item = pending.pop()
        count += 1
        if count > 30000:
            raise SourceError(
                "invalid_response", "Metadados Genius excedem o limite de leitura."
            )
        if isinstance(item, dict):
            yield item
            pending.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            pending.extend(v for v in item if isinstance(v, (dict, list)))


def lyric_text(node):
    if (
        node.tag in {"script", "style", "noscript", "button", "nav", "footer"}
        or node.attrs.get("data-exclude-from-selection") == "true"
    ):
        return ""
    if node.tag == "br":
        return "\n"
    return "".join(lyric_text(c) if isinstance(c, Node) else c for c in node.children)


def parse_page(track, html, url, metadata):
    if not allowed_page(url):
        raise SourceError(
            "invalid_response", "Endereço fora das páginas de música do Genius."
        )
    root = Document(html).root
    expected = metadata.get("genius_song_id")
    candidates, tag_index = [], {}
    for script in root.find(lambda n: n.tag == "script"):
        for data in embedded_json(script.text()):
            for song in dictionaries(data):
                if song.get("type") == "tag" and type(song.get("id")) is int:
                    name = song.get("name")
                    if isinstance(name, str) and name.strip():
                        tag_index.setdefault(song["id"], set()).add(name.strip())
                identity = {
                    **song,
                    "primary_artist": song.get("primary_artist")
                    or song.get("primaryArtist"),
                }
                if (
                    type(song.get("id")) is int
                    and song["id"] == expected
                    and source_identity(track, identity)
                ):
                    candidates.append(song)
    headings = root.find(lambda n: n.tag == "h1")
    title_matches = any(
        song_title(re.sub(r"\s+lyrics\s*$", "", h.visible_text(), flags=re.I))
        == song_title(track.title)
        for h in headings
    )
    if not candidates or not title_matches:
        raise SourceError(
            "invalid_response",
            "A página Genius não confirmou o ID, título e artista da faixa.",
        )
    # Só tags do objeto da música correspondente, nunca do álbum ou do artista.
    tag_sets = []
    codes = set()
    for song in candidates:
        tags = song.get("tags", [])
        if isinstance(tags, list):
            tag_sets.append(
                {
                    t["name"].strip()
                    for t in tags
                    if isinstance(t, dict)
                    and isinstance(t.get("name"), str)
                    and t["name"].strip()
                }
            )
            for tag in tags:
                # IDs só resolvem para entidades explicitamente do tipo tag.
                if type(tag) is int and len(tag_index.get(tag, set())) == 1:
                    tag_sets.append(tag_index[tag])
        code = language_code(song.get("language"))
        if code:
            codes.add(code)
    tags = sorted(set.union(*tag_sets)) if tag_sets else []
    containers = root.find(lambda n: n.attrs.get("data-lyrics-container") == "true")

    # Containers internos não podem repetir a mesma letra na contagem.
    def collect(node, inside=False):
        current = node.attrs.get("data-lyrics-container") == "true"
        if current and not inside:
            return [lyric_text(node)]
        result = []
        for child in node.children:
            if isinstance(child, Node):
                result.extend(collect(child, inside or current))
        return result

    text = "\n".join(collect(root)).strip() if containers else ""
    base = {
        "matched": True,
        "scope": "song",
        "source_family": "genius",
        "method": "public_page",
        "genius_web_version": VERSION,
        "genius_song_id": expected,
        "source_title": metadata.get("source_title"),
        "source_artist": metadata.get("source_artist"),
        "tags": tags,
        "matching_rule": "title_primary_artist",
        "page_identity_verified": True,
        "lyrics_found": bool(text),
        "source_text_hash": hashlib.sha256(text.encode()).hexdigest() if text else "",
        "reason": "Página da música conferida por scraping; tags da obra e idioma permanecem evidências separadas.",
    }
    if text:
        if re.fullmatch(r"\s*\[Instrumental\]\s*", text, re.I):
            base.update(
                language="zxx",
                instrumental=True,
                verification_method="explicit_instrumental_marker",
                reason="A letra da página está explicitamente marcada apenas como instrumental.",
            )
        else:
            base.update(analyze_lyrics(text))
    base["text_language"] = base.get("language", "und")
    base["declared_language"] = next(iter(codes)) if len(codes) == 1 else None
    if len(codes) > 1:
        base.update(
            metadata_conflict=True,
            reason="Metadados Genius divergentes; somente a análise do texto pode definir o idioma.",
        )
    elif codes:
        code = next(iter(codes))
        if base.get("language") not in {None, "und", "mul", code}:
            base.update(
                metadata_conflict=True,
                reason="Idioma declarado pelo Genius diverge do texto. O idioma analisado no texto é preservado; o metadado fica registrado como divergente.",
            )
        elif base.get("language") in {None, "und"}:
            base.update(
                language="und",
                verification_method="metadata_candidate_only",
                reason="Genius informou um idioma, mas o texto disponível não permite confirmá-lo. A música segue para as próximas fontes.",
            )
    base.setdefault("language", "und")
    return base


class GeniusReader(LanguageSourceVerifier):
    def __init__(self, source_stop, gate):
        super().__init__(source_stop, broad=True)
        self.gate = gate
        self.http = None
        self.gates["https://genius.com"] = gate

    def close(self):
        if self.http is not None:
            self.http.close()
            self.http = None

    def client(self):
        # A fila Genius usa um worker. Reutilizar o pool evita renegociar uma
        # conexão por música, sem aumentar concorrência ou frequência de acesso.
        if self.http is None or self.http.is_closed:
            self.http = httpx.Client(
                timeout=15,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
                follow_redirects=False,
                trust_env=False,
            )
        return self.http

    def allows(self, url):
        return allowed_page(url) or allowed_page(url, robots=True)

    def _rules_for(self, client, url, cancel):
        rules = super()._rules_for(client, url, cancel)
        self.gate.interval = max(self.gate.interval, rules.crawl_delay(USER_AGENT) or 0)
        self.gates["https://genius.com"] = self.gate
        return rules

    def read(self, track, url, metadata, cancel):
        self.trace = {"requests": 0, "http_responses": {}}
        if not allowed_page(url):
            raise SourceError(
                "invalid_response",
                "Genius retornou um endereço de música incompatível.",
            )
        try:
            client = self.client()
            rules = self._rules_for(client, url, cancel)
            if not rules.can_fetch(USER_AGENT, url):
                raise SourceError(
                    "request_blocked",
                    "Genius não permite a leitura desta página por scraping.",
                )
            text, final_url = self._get(client, url, cancel, rules=rules)
            payload = parse_page(track, text, final_url, metadata)
            return payload, final_url
        except SourceError:
            raise
        except httpx.HTTPError as exc:
            raise SourceError(
                "unavailable", "Falha na leitura da página pública do Genius."
            ) from exc
        except (ValueError, TypeError, RecursionError) as exc:
            raise SourceError(
                "invalid_response",
                "Formato da página Genius incompatível com a leitura.",
            ) from exc


def collect(enricher, track, saved=None):
    saved = saved or {}
    if getattr(enricher.context, "metadata", None) is None:
        enricher.context.metadata = {}
    stop = enricher.provider_events[PROVIDER]
    check_stop(enricher.cancel_event)
    if stop.is_set():
        raise SourceStopped()
    api = saved.get("genius_language")
    if api_completed(track, api):
        metadata, url = dict(api.payload), api.url
    else:
        old = saved.get(PROVIDER)
        if (
            old
            and old.payload.get("_identity") == recording_key(track)
            and old.payload.get("genius_song_id")
            and allowed_page(old.url)
        ):
            metadata, url = dict(old.payload), old.url
        else:
            previous = getattr(enricher.context, "source_stop", None)
            enricher.context.source_stop = stop
            try:
                metadata, url = lookup(enricher, track)
                enricher.context.api_discovery = (dict(metadata), url)
            finally:
                enricher.context.source_stop = previous
    if not metadata.get("matched"):
        return {
            "matched": False,
            "scope": "song",
            "source_family": "genius",
            "method": "public_page",
            "genius_web_version": VERSION,
            "reason": "Busca Genius já concluída sem página correspondente; scraping não foi necessário.",
        }, ""
    if enricher.genius_reader is None:
        enricher.genius_reader = GeniusReader(stop, enricher.gates["genius.com"])
    reader = enricher.genius_reader
    report = getattr(enricher.context, "report", None) or (lambda *args: None)
    for attempt in range(3):
        check_stop(enricher.cancel_event)
        if stop.is_set():
            raise SourceStopped()
        report("request", "Scraping Genius · GET " + url)
        try:
            return reader.read(track, url, metadata, enricher.cancel_event)
        except SourceError as error:
            trace = enricher.context.metadata
            remaining = register_failure(trace)
            if error.http_status in {404, 410}:
                return {
                    "matched": False,
                    "scope": "song",
                    "source_family": "genius",
                    "method": "public_page",
                    "genius_web_version": VERSION,
                    "genius_song_id": metadata.get("genius_song_id"),
                    "reason": "A página Genius correspondente foi removida ou não existe mais.",
                }, url
            if error.http_status == 429:
                error.outcome = "rate_limit"
            if not remaining or error.outcome not in {
                "unavailable",
                "rate_limit",
                "invalid_response",
            }:
                raise
            delay = retry_delay(PROVIDER, trace["failures"] - 1, error.retry_after)
            enricher.gates["genius.com"].defer(delay)
            report("waiting", f"Scraping Genius · nova tentativa em {delay:.0f}s.")
            if delay > 60:
                raise
        finally:
            trace = enricher.context.metadata
            trace["method"] = "public_page"
            trace["requests"] = trace.get("requests", 0) + reader.trace.get(
                "requests", 0
            )
            if reader.trace.get("http_status"):
                trace["http_status"] = reader.trace["http_status"]
            counts = trace.setdefault("http_responses", {})
            for code, count in reader.trace.get("http_responses", {}).items():
                counts[code] = counts.get(code, 0) + count
