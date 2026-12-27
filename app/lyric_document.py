"""Texto original e identidade da música; nenhum texto é persistido aqui."""

from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

from app.domain import LANGUAGES
from app.language_detection import analyze_lyrics
from app.lyric_identity import identity_rule, PERSONAL_MATCH


class Node:
    def __init__(self, tag="", attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def text(self):
        return " ".join(c.text() if isinstance(c, Node) else c for c in self.children)

    def visible_text(self):
        if self.tag in {"script", "style", "noscript", "svg", "nav", "footer"}:
            return ""
        return " ".join(
            c.visible_text() if isinstance(c, Node) else c for c in self.children
        )

    def find(self, predicate):
        result = [self] if predicate(self) else []
        for child in self.children:
            if isinstance(child, Node):
                result.extend(child.find(predicate))
        return result


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root, self.nodes = Node(), 0
        self.stack = [self.root]
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.nodes += 1
        if self.nodes > 30000 or len(self.stack) > 128:
            raise ValueError("Document too complex")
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


def language_code(value):
    if isinstance(value, dict):
        value = value.get("alternateName") or value.get("name")
    if not isinstance(value, str):
        return None
    names = {
        "english": "en",
        "portuguese": "pt",
        "spanish": "es",
        "french": "fr",
        "german": "de",
        "italian": "it",
        "japanese": "ja",
    }
    value = names.get(value.lower(), value.replace("_", "-"))
    if value not in LANGUAGES:
        value = value.split("-")[0].lower()
    return value if value in LANGUAGES and value not in {"und", "mul"} else None


def text_blocks(root):
    """Blocos completos em ordem; repetições do refrão são preservadas."""
    blocks = []
    for meta in root.find(
        lambda n: n.tag == "meta" and n.attrs.get("property") == "og:title"
    ):
        if meta.attrs.get("content"):
            blocks.append({"kind": "heading", "text": meta.attrs["content"]})
    main = root.find(lambda n: n.tag == "main" or n.attrs.get("role") == "main")
    articles = root.find(lambda n: n.tag == "article")
    content = main[0] if len(main) == 1 else articles[0] if len(articles) == 1 else root
    block_tags = {
        "div",
        "p",
        "section",
        "article",
        "main",
        "h1",
        "h2",
        "h3",
        "h4",
        "li",
        "table",
    }

    def walk(node):
        if node.tag in {"script", "style", "noscript", "svg", "nav", "footer", "aside"}:
            return
        children = [c for c in node.children if isinstance(c, Node)]
        nested = any(c.find(lambda n: n.tag in block_tags) for c in children)
        if node.tag in {"h1", "h2", "h3", "h4", "title"} or (
            node.tag in {"p", "div", "section", "li"} and not nested
        ):
            text = re.sub(r"\s+", " ", node.visible_text()).strip()
            if text:
                blocks.append(
                    {
                        "kind": (
                            "heading"
                            if node.tag in {"h1", "h2", "h3", "h4", "title"}
                            else "text"
                        ),
                        "text": text,
                    }
                )
                return
        for child in children:
            walk(child)

    walk(content)
    # Não truncar uma letra e confundir um trecho com o idioma dominante.
    if len(blocks) > 80 or sum(len(b["text"]) for b in blocks) > 60000:
        return []
    return [{"id": index, **block} for index, block in enumerate(blocks)]


def selected_lyrics(track, blocks, selection, *, relaxed):
    """Índices e nomes precisam existir no documento; texto nunca vem do modelo."""
    if not isinstance(selection, dict) or selection.get("original") is not True:
        return None
    ti, ai, indices = (
        selection.get("title_block"),
        selection.get("artist_block"),
        selection.get("lyrics_blocks"),
    )
    if (
        type(ti) is not int
        or type(ai) is not int
        or not isinstance(indices, list)
        or not indices
        or len(indices) > 80
        or any(type(i) is not int for i in indices)
    ):
        return None
    if (
        any(i < 0 or i >= len(blocks) for i in [ti, ai, *indices])
        or blocks[ti]["kind"] != "heading"
    ):
        return None
    title, artist = selection.get("title"), selection.get("artist")
    if (
        not isinstance(title, str)
        or not isinstance(artist, str)
        or not title.strip()
        or not artist.strip()
    ):
        return None
    if not re.search(
        r"(?<!\w)" + re.escape(title) + r"(?!\w)", blocks[ti]["text"]
    ) or not re.search(r"(?<!\w)" + re.escape(artist) + r"(?!\w)", blocks[ai]["text"]):
        return None
    rule = identity_rule(track, title, [artist], relaxed=relaxed)
    if not rule:
        return None
    ordered = sorted(set(indices))
    if any(blocks[i]["kind"] != "text" for i in ordered):
        return None
    text = "\n".join(blocks[i]["text"] for i in ordered)
    return {
        **analyze_lyrics(text),
        "verification_method": "lyrics_detector",
        "extraction_method": "codex_block_selection",
        "matching_rule": PERSONAL_MATCH if relaxed else rule,
        "source_title": title,
        "source_artist": artist,
        "selected_blocks": ordered,
    }


def declared_track_metadata(track, text, url):
    """Lê apenas o idioma explícito de um registro com Spotify ID e ISRC exatos."""
    from app.taxonomy import normalize

    parsed = urlsplit(url)
    track_id = (track.uri or "").removeprefix("spotify:track:")
    if (
        parsed.hostname != "spotify.checkleaked.cc"
        or parsed.path != "/tracks/" + track_id
        or not track.isrc
    ):
        return None
    root = Document(text).root
    linked = root.find(
        lambda n: n.tag == "a"
        and urlsplit(n.attrs.get("href", "")).hostname == "open.spotify.com"
        and urlsplit(n.attrs.get("href", "")).path == "/track/" + track_id
    )
    headings = root.find(lambda n: n.tag == "h1")
    title = (
        re.sub(
            r"\s+Spotify streams.*$", "", headings[0].visible_text(), flags=re.I
        ).strip()
        if headings
        else ""
    )
    if not linked or normalize(title) != normalize(track.title):
        return None
    fields = {}
    for container in root.find(lambda n: n.tag == "dl"):
        key = ""
        for node in container.find(lambda n: n.tag in {"dt", "dd"}):
            if node.tag == "dt":
                key = node.visible_text().strip()
            elif key:
                fields.setdefault(key, set()).add(node.visible_text().strip())
    if (
        fields.get("ISRC") != {track.isrc.upper()}
        or len(fields.get("Language", set())) != 1
    ):
        return None
    code = language_code(next(iter(fields["Language"])))
    if not code:
        return None
    return {
        "matched": True,
        "scope": "recording",
        "language": code,
        "verification_method": "spotify_id_isrc_declared_language",
        "source_title": title,
        "source_isrc": track.isrc,
        "reason": "Idioma declarado por faixa no índice público, com Spotify ID, título e ISRC correspondentes. Não inferido pelo artista ou pelo álbum.",
    }


def verified_document(track, text, url, *, relaxed=False, extractor=None):
    """Ignora idioma da interface, país, biografia e texto de snippets."""
    if (urlsplit(url).hostname or "") == "spotify.checkleaked.cc":
        return declared_track_metadata(track, text, url)
    if (urlsplit(url).hostname or "").removeprefix("www.") == "lrclib.net":
        try:
            data = json.loads(text)
            record_id = int(urlsplit(url).path.rsplit("/", 1)[-1])
            rule = identity_rule(
                track,
                data.get("trackName", ""),
                [data.get("artistName", "")],
                data.get("duration", 0) * 1000 or None,
                relaxed=relaxed,
            )
            if type(data.get("id")) is not int or data["id"] != record_id or not rule:
                return None
            base = {
                "matching_rule": rule,
                "source_title": data.get("trackName"),
                "source_artist": data.get("artistName"),
            }
            if (
                data.get("instrumental") is True
                and not data.get("plainLyrics")
                and not data.get("syncedLyrics")
            ):
                return {
                    **base,
                    "language": "zxx",
                    "verification_method": "lrclib_instrumental",
                }
            lyrics = data.get("plainLyrics") or data.get("syncedLyrics")
            return (
                {
                    **base,
                    **analyze_lyrics(lyrics),
                    "verification_method": "lyrics_detector",
                }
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
            composition = "MusicComposition" in (types or [])
            if "MusicRecording" not in (types or []) and not (relaxed and composition):
                continue
            artists = node.get("byArtist") or node.get("performer") or []
            artists = artists if isinstance(artists, list) else [artists]
            names = [a.get("name", "") for a in artists if isinstance(a, dict)]
            rule = identity_rule(track, node.get("name", ""), names, relaxed=relaxed)
            if not rule:
                continue
            different_isrc = bool(
                node.get("isrcCode")
                and track.isrc
                and str(node["isrcCode"]).upper() != track.isrc.upper()
            )
            if different_isrc and not relaxed:
                continue
            base = {
                "matching_rule": (
                    PERSONAL_MATCH if composition or different_isrc else rule
                ),
                "source_title": node.get("name"),
                "source_artist": names[0] if names else "",
            }
            codes = node.get("inLanguage", [])
            codes = codes if isinstance(codes, list) else [codes]
            codes = {code for value in codes if (code := language_code(value))}
            if len(codes) == 1:
                results.append(
                    {
                        **base,
                        "language": next(iter(codes)),
                        "verification_method": "recording_language_metadata",
                    }
                )
            work = node.get("recordingOf") or {}
            lyrics = (
                node.get("lyrics")
                or (work.get("lyrics") if isinstance(work, dict) else {})
                or {}
            )
            if isinstance(lyrics, dict) and isinstance(lyrics.get("text"), str):
                results.append(
                    {
                        **base,
                        **analyze_lyrics(lyrics["text"]),
                        "verification_method": "lyrics_detector",
                    }
                )
    content = root
    if (urlsplit(url).hostname or "").removeprefix("www.") == "vagalume.com.br":
        containers = root.find(lambda n: n.attrs.get("id") == "lyricContent")
        content = containers[0] if len(containers) == 1 else Node()
    headings = content.find(lambda n: n.tag == "h1")
    credits = content.find(lambda n: n.tag == "h2")
    title = (
        re.sub(
            r"\s+(?:lyrics|letra)\s*$", "", headings[0].visible_text(), flags=re.I
        ).strip()
        if headings
        else ""
    )
    rule, artist = "", ""
    for credit in credits:
        artist = credit.visible_text().strip()
        rule = identity_rule(track, title, [artist], relaxed=relaxed)
        if rule:
            break
    if rule:
        lyrics_nodes = content.find(
            lambda n: n.attrs.get("id") in {"songLyricsDiv", "lyrics"}
            or "lyric-original" in n.attrs.get("class", "").split()
            or n.attrs.get("data-lyrics-container") == "true"
        )
        if lyrics_nodes:
            lyrics = "\n".join(n.visible_text() for n in lyrics_nodes)
            results.append(
                {
                    **analyze_lyrics(lyrics),
                    "verification_method": "lyrics_detector",
                    "matching_rule": rule,
                    "source_title": title,
                    "source_artist": artist,
                }
            )
    if not results and extractor:
        blocks = text_blocks(root)
        if blocks:
            selection = extractor(track, blocks)
            selected = selected_lyrics(track, blocks, selection, relaxed=relaxed)
            if selected:
                results.append(selected)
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
