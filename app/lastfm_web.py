"""Leitura experimental da página pública da faixa, em navegador isolado."""

from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
import re
import time
from urllib.parse import quote, unquote_plus, urlparse

from app.enrichment import same_recording, artist_words, words
from app.evidence import SourceError
from app.jobs import check_stop, SourceStopped
from app.retry import register_failure, retry_delay, retry_after_seconds


def track_path(url, tags=False):
    return catalogue_path(url, "recording", tags)


def catalogue_path(url, scope, tags=False):
    parsed = urlparse(url)
    if parsed.netloc and parsed.hostname not in {"www.last.fm", "last.fm"}:
        return None
    suffix = r"/\+tags" if tags else ""
    route = {
        "recording": r"/music/([^/]+)/_/([^/]+)",
        "release": r"/music/([^/]+)/([^/]+)",
        "artist": r"/music/([^/]+)",
    }[scope]
    match = re.fullmatch(route + suffix + r"/?", parsed.path)
    return tuple(unquote_plus(part) for part in match.groups()) if match else None


def page_payload(track, data):
    """A seção de tags precisa apontar para a mesma faixa do cabeçalho."""
    identity = track_path(data.get("url", ""))
    section = next(
        (
            item
            for item in data.get("sections", [])
            if identity and track_path(item.get("url", ""), tags=True) == identity
        ),
        None,
    )
    duration = data.get("duration", "").strip()
    milliseconds = None
    if re.fullmatch(r"\d+:\d{2}(?::\d{2})?", duration):
        seconds = 0
        for part in duration.split(":"):
            seconds = seconds * 60 + int(part)
        milliseconds = seconds * 1000 or None
    matched = (
        identity is not None
        and section is not None
        and same_recording(
            track, data.get("title", ""), [data.get("artist", "")], milliseconds
        )
        and same_recording(track, identity[1], [identity[0]], milliseconds)
    )
    return {
        "matched": bool(matched),
        "scope": "recording",
        "source_family": "lastfm",
        "method": "public_page",
        "tags": (
            sorted(
                {
                    tag.strip()
                    for tag in section.get("tags", [])
                    if isinstance(tag, str) and tag.strip()
                }
            )
            if matched
            else []
        ),
        "reason": (
            "Tags da faixa obtidas por scraping da página pública; modo experimental."
            if matched
            else "Página ou seção de tags sem correspondência segura com esta gravação."
        ),
    }


def context_payload(track, data, scope):
    identity = catalogue_path(data.get("url", ""), scope)
    section = next(
        (
            item
            for item in data.get("sections", [])
            if identity
            and catalogue_path(item.get("url", ""), scope, tags=True) == identity
        ),
        None,
    )
    artist = track.artists[0]["name"] if track.artists else ""
    matched = bool(
        identity and section and artist_words(identity[0]) == artist_words(artist)
    )
    if scope == "release":
        matched = (
            matched
            and words(identity[1]) == words(track.album)
            and words(data.get("title", "")) == words(track.album)
            and artist_words(data.get("artist", "")) == artist_words(artist)
        )
    else:
        matched = matched and artist_words(data.get("title", "")) == artist_words(
            artist
        )
    return {
        "matched": bool(matched),
        "scope": scope,
        "source_family": "lastfm",
        "method": "public_page",
        "recording_match": False,
        "album_tags" if scope == "release" else "artist_tags": (
            sorted(
                {
                    tag.strip()
                    for tag in section.get("tags", [])
                    if isinstance(tag, str) and tag.strip()
                }
            )
            if matched
            else []
        ),
        "reason": "Scraping do álbum ou artista após ausência de tags seguras da faixa; apenas contexto para revisão, sem atribuição automática de gênero.",
    }


class LastfmWeb:
    """Um worker possui o navegador e o fecha na mesma thread ao fim da sessão."""

    def __init__(self, channel, cancel_event, source_event, gate, *, headless=True):
        self.channel, self.cancel_event, self.source_event = (
            channel,
            cancel_event,
            source_event,
        )
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lastfm-web")
        self.playwright = self.browser = self.context = None
        self.page = None
        self.gate = gate
        self.headless = headless
        self.page_cache = OrderedDict()
        self.blocked_pages = set()

    def check(self):
        check_stop(self.cancel_event)
        if self.source_event.is_set():
            raise SourceStopped()

    def read(self, track, metadata, report):
        return self.pool.submit(self._read, track, metadata, report).result()

    def _start(self):
        from playwright.sync_api import sync_playwright, Error

        if self.browser is not None:
            if not self.browser.is_connected() or self.page.is_closed():
                raise SourceError(
                    "configuration",
                    "O navegador do Last.fm foi fechado. Retome a fonte para abrir uma nova sessão e mantenha a janela aberta durante a coleta.",
                )
            return
        try:
            self.playwright = sync_playwright().start()
            self.browser = self.playwright.chromium.launch(
                channel=self.channel or None,
                headless=self.headless,
                chromium_sandbox=True,
                timeout=15000,
            )
            self.context = self.browser.new_context()
            # A coleta usa texto e tags; players e prévias não são carregados.
            self.context.route(
                "**/*",
                lambda route: (
                    route.abort()
                    if (
                        route.request.resource_type == "media"
                        or re.search(
                            r"\.(?:mp3|mp4|m4a|aac|ogg|wav|flac|m3u8|webm)(?:[?#]|$)",
                            route.request.url,
                            re.I,
                        )
                    )
                    else route.continue_()
                ),
            )
            self.page = self.context.new_page()
        except Error:
            self._close()
            raise SourceError(
                "configuration",
                "Navegador Last.fm indisponível. Instale Chromium com python -m playwright install chromium ou configure LASTFM_BROWSER_CHANNEL=chrome. O sandbox precisa estar disponível. LASTFM_BROWSER_HEADLESS=false também precisa de uma sessão gráfica local.",
            ) from None

    def _read(self, track, metadata, report):
        artist = track.artists[0]["name"] if track.artists else ""
        prefix = "https://www.last.fm/music/" + quote(artist, safe="")
        targets = [("recording", prefix + "/_/" + quote(track.title, safe=""))]
        if track.album:
            targets.append(("release", prefix + "/" + quote(track.album, safe="")))
        targets.append(("artist", prefix))
        first = last_error = None
        for scope, url in targets:
            self.check()
            if scope != "recording":
                report(
                    "fallback",
                    f"Scraping: consultando {'álbum' if scope == 'release' else 'artista'} como contexto para revisão.",
                )
            for attempt in range(3):
                metadata.pop("blocked_cache_hit", None)
                try:
                    result = self._page(track, url, scope, metadata, report)
                    break
                except SourceError as error:
                    remaining = (
                        metadata.get("failures", 0) < 3
                        if metadata.get("blocked_cache_hit")
                        else register_failure(metadata)
                    )
                    if error.outcome == "request_blocked" and remaining:
                        last_error = error
                        report(
                            "fallback",
                            "Scraping: esta página foi recusada; tentando a próxima origem de tags sem repetir a URL.",
                        )
                        result = None
                        break
                    if (
                        error.outcome
                        not in {"unavailable", "invalid_response", "rate_limit"}
                        or not remaining
                    ):
                        raise
                    delay = max(retry_delay("lastfm", attempt), error.retry_after or 0)
                    self.gate.defer(delay)
                    if delay > 60:
                        raise
                    report(
                        "retry",
                        f"Scraping: falha {metadata['failures']}/3 nesta música. Nova tentativa após {delay:.0f}s.",
                    )
            if result is None:
                continue
            first = first or result
            payload = result[0]
            if payload.get("matched") and any(
                payload.get(key) for key in ("tags", "album_tags", "artist_tags")
            ):
                return result
        if last_error:
            raise last_error
        payload, url = first
        return {
            **payload,
            "matched": False,
            "reason": "Páginas consultadas sem tags utilizáveis para esta faixa, álbum ou artista.",
        }, url

    def _page(self, track, url, scope, metadata, report):
        from playwright.sync_api import Error, TimeoutError

        self.check()
        key = (scope, url)
        if url in self.blocked_pages:
            metadata["blocked_cache_hit"] = True
            raise SourceError(
                "request_blocked",
                "Esta página já foi recusada nesta sessão e não foi consultada novamente.",
            )
        cached = self.page_cache.get(key)
        if cached:
            self.page_cache.move_to_end(key)
            metadata["page_cache_hits"] = metadata.get("page_cache_hits", 0) + 1
            report(
                "cached",
                "Scraping: tags reais desta página reutilizadas; sem nova navegação.",
            )
            payload = (
                page_payload(track, cached[1])
                if scope == "recording"
                else context_payload(track, cached[1], scope)
            )
            return payload, url
        self.gate.wait(self.cancel_event, self.source_event, report)
        self._start()
        page = self.page
        try:
            report("request", f"Scraping · navegador · página de {scope} no Last.fm")
            metadata["requests"] = metadata.get("requests", 0) + 1
            response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            self.check()
            status = response.status if response else None
            metadata["http_status"] = status
            if status is not None:
                responses = metadata.setdefault("http_responses", {})
                responses[str(status)] = responses.get(str(status), 0) + 1
            report("response", f"Página pública · HTTP {status or '—'}")
            if status == 404:
                return {
                    "matched": False,
                    "method": "public_page",
                    "reason": "Faixa não encontrada na página pública.",
                }, url
            if status == 429:
                raise SourceError(
                    "rate_limit",
                    "Last.fm limitou a leitura das páginas públicas. Retome mais tarde.",
                    status,
                    retry_after=retry_after_seconds(response.headers.get("retry-after"))
                    or 60,
                )
            if status == 406:
                self.blocked_pages.add(url)
                raise SourceError(
                    "request_blocked",
                    "O firewall do Last.fm recusou esta página. Nenhuma tag foi obtida e a URL não será repetida nesta sessão.",
                    status,
                )
            if status in {401, 403, 418}:
                raise SourceError(
                    "access_blocked",
                    "O firewall do Last.fm bloqueou esta navegação. Nenhuma tag foi obtida. As outras fontes continuam; a coleta Last.fm depende de acesso permitido pelo site.",
                    status,
                )
            if status and status >= 500:
                raise SourceError(
                    "unavailable",
                    "Página pública do Last.fm temporariamente indisponível.",
                    status,
                )
            if status != 200 or urlparse(page.url).hostname not in {
                "www.last.fm",
                "last.fm",
            }:
                raise SourceError(
                    "invalid_response",
                    "Last.fm não devolveu a página pública esperada.",
                    status,
                )
            deadline = time.monotonic() + 12
            heading = page.locator("h1.header-new-title")
            while not heading.count() and time.monotonic() < deadline:
                self.check()
                try:
                    heading.wait_for(state="visible", timeout=500)
                except TimeoutError:
                    continue
            if not heading.count():
                challenge = re.search(
                    r"Client Challenge|captcha|request was blocked",
                    page.content(),
                    re.I,
                )
                raise SourceError(
                    "access_blocked" if challenge else "invalid_response",
                    (
                        "Last.fm exige verificação de acesso; nenhuma tag foi coletada."
                        if challenge
                        else "O HTML do Last.fm não contém o cabeçalho esperado; é necessário revisar o leitor da página."
                    ),
                    status,
                )
            self.check()
            data = page.evaluate("""() => {
                const header = document.querySelector('.header-new-content');
                const length = [...document.querySelectorAll('dt')].find(el => el.textContent.trim() === 'Length');
                return {
                    title: header?.querySelector('h1.header-new-title')?.textContent.trim() || '',
                    artist: header?.querySelector('[itemprop="byArtist"] [itemprop="name"]')?.textContent.trim() || '',
                    url: header?.querySelector('link[itemprop="url"]')?.getAttribute('href') || document.querySelector('link[rel="canonical"]')?.getAttribute('href') || location.href,
                    duration: length?.nextElementSibling?.textContent.trim() || '',
                    sections: [...document.querySelectorAll('section.catalogue-tags')].map(section => ({
                        url: section.querySelector('a.tags-view-all')?.getAttribute('href') || '',
                        tags: [...section.querySelectorAll('ul.tags-list--global > li.tag > a')].map(el => el.textContent.trim())
                    }))
                };
            }""")
            payload = (
                page_payload(track, data)
                if scope == "recording"
                else context_payload(track, data, scope)
            )
            if payload.get("matched"):
                self.page_cache[key] = (time.monotonic(), data)
                if len(self.page_cache) > 512:
                    self.page_cache.popitem(last=False)
            return payload, url
        except TimeoutError:
            raise SourceError(
                "unavailable",
                "A página pública do Last.fm excedeu o tempo de consulta.",
            ) from None
        except Error:
            if not self.browser.is_connected() or page.is_closed():
                raise SourceError(
                    "configuration",
                    "O navegador do Last.fm foi fechado durante a consulta. Retome a fonte e mantenha a janela aberta durante a coleta.",
                ) from None
            raise SourceError(
                "unavailable", "Falha de navegação na página pública do Last.fm."
            ) from None

    def _close(self):
        from playwright.sync_api import Error

        for resource in (self.context, self.browser):
            if resource:
                try:
                    resource.close()
                except Error:
                    pass
        try:
            if self.playwright:
                self.playwright.stop()
        finally:
            self.playwright = self.browser = self.context = None
            self.page = None
            self.page_cache.clear()
            self.blocked_pages.clear()

    def close(self):
        try:
            self.pool.submit(self._close).result()
        finally:
            self.pool.shutdown(wait=True, cancel_futures=True)
