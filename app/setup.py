"""Preparação local, sem chamadas de rede nem exposição de credenciais."""

from dataclasses import dataclass
import re
from urllib.parse import urlparse


@dataclass(frozen=True)
class SetupCheck:
    name: str
    ready: bool
    required: bool
    detail: str


def valid_callback(uri):
    try:
        parsed = urlparse(uri)
        port = parsed.port
        reserved = (
            "/settings",
            "/tracks",
            "/track",
            "/genres",
            "/tag-mappings",
            "/enrichment",
            "/languages",
            "/playlists",
            "/cleanup",
            "/static",
            "/backups",
            "/jobs",
            "/preview",
            "/execute",
            "/proposals",
            "/health",
            "/api/progress",
            "/auth/start",
            "/auth/disconnect",
        )
        available_path = (
            bool(re.fullmatch(r"/[A-Za-z0-9_/-]+", parsed.path))
            and "//" not in parsed.path
            and not any(
                parsed.path == path or parsed.path.startswith(path + "/")
                for path in reserved
            )
        )
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and available_path
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
            and (port is None or 1 <= port <= 65535)
        )
    except (ValueError, TypeError):
        return False


def setup_checks(settings, connected, sources):
    return [
        SetupCheck(
            "Aplicativo Spotify",
            bool(settings.spotify_client_id.strip()),
            True,
            "Preencha SPOTIFY_CLIENT_ID no .env e reinicie a aplicação.",
        ),
        SetupCheck(
            "Retorno local",
            valid_callback(settings.redirect_uri),
            True,
            "Informe em SPOTIFY_REDIRECT_URI a URI local já cadastrada no Spotify. "
            "A aplicação utiliza o caminho configurado; a porta precisa corresponder à instalação.",
        ),
        SetupCheck(
            "Autorização da conta",
            bool(connected),
            True,
            "Use Conectar Spotify nesta página. A autorização salva será verificada na próxima consulta.",
        ),
        SetupCheck(
            "Origens da biblioteca",
            bool(sources.get("liked") or sources.get("playlists")),
            True,
            "Selecione as curtidas ou pelo menos uma playlist e salve as origens.",
        ),
        SetupCheck(
            "MusicBrainz",
            bool(settings.contact.strip())
            and settings.contact.strip() != "your-email@example.com",
            False,
            "Preencha MUSICBRAINZ_CONTACT com um contato válido para consultar estilos e datas de gravações.",
        ),
        SetupCheck(
            "Last.fm · scraping" if settings.lastfm_mode == "web" else "Last.fm · API",
            settings.lastfm_mode == "web" or bool(settings.lastfm_key.strip()),
            False,
            "LASTFM_MODE=api usa chave com Pro; LASTFM_MODE=web usa a página pública em navegador isolado, em modo experimental.",
        ),
        SetupCheck(
            "ListenBrainz",
            bool(settings.contact.strip()),
            False,
            "Sem chave. Usa a identidade verificada no MusicBrainz; configure MUSICBRAINZ_CONTACT.",
        ),
        SetupCheck(
            "Discogs",
            bool(settings.discogs_token.strip()),
            False,
            "Preencha DISCOGS_TOKEN com seu token pessoal para consultar estilos dos lançamentos.",
        ),
        SetupCheck(
            "Genius · idiomas",
            bool(settings.genius_access_token),
            False,
            "Preencha GENIUS_ACCESS_TOKEN com o Client Access Token gratuito de genius.com/api-clients. Busca metadados, sem baixar letras.",
        ),
    ]
