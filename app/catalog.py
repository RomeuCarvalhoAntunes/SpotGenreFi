"""Filtros compartilhados pelo catálogo e pelo relatório de revisão."""

import csv
from io import StringIO
import json

from sqlalchemy import Text, or_, select

from app.db import revision
from app.domain import LANGUAGES, catalogued, publicable
from app.models import CatalogDecision, Genre, Origin, Track
from app.cataloguing import review_category_sql
from app.review_reasons import REVIEW_REASONS

CLASSIFICATION_LABELS = {
    "pending": "Pendente",
    "suggested": "Revisar",
    "automatic": "Automática",
    "confirmed": "Confirmada",
}


def catalog_query(
    session, q="", status="", genre="", language="", source="", review_reason=""
):
    if review_reason and review_reason not in REVIEW_REASONS:
        raise ValueError("Motivo de revisão inválido.")
    if review_reason:
        status = "review"
    query = select(Track)
    if source:
        query = query.where(
            Track.uri.in_(select(Origin.track_uri).where(Origin.source_id == source))
        )
    if q:
        query = query.where(
            or_(
                Track.title.ilike(f"%{q}%"),
                Track.album.ilike(f"%{q}%"),
                Track.artists.cast(Text).ilike(f"%{q}%"),
            )
        )
    if status == "review":
        profiles = {item.id: item for item in session.scalars(select(Genre))}
        archived = [
            item.id
            for item in profiles.values()
            if item.archived or (item.dominant and profiles[item.dominant].archived)
        ]
        query = query.where(
            or_(
                Track.status.in_(["pending", "suggested"]),
                (Track.status == "automatic")
                & (Track.classification_revision != revision(session)["taxonomy"]),
                Track.genre_id.in_(archived),
            )
        )
    elif status == "ready":
        profiles = {item.id: item for item in session.scalars(select(Genre))}
        available = [
            item.id
            for item in profiles.values()
            if not item.archived
            and not (item.dominant and profiles[item.dominant].archived)
        ]
        query = query.where(
            Track.status.in_(["automatic", "confirmed"]),
            Track.genre_id.in_(available),
            or_(
                Track.status == "confirmed",
                Track.classification_revision == revision(session)["taxonomy"],
            ),
        )
    elif status:
        query = query.where(Track.status == status)
    if review_reason:
        query = query.where(review_category_sql() == review_reason)
    if language == "unresolved":
        query = query.where(Track.language.in_(["und", "mul"]))
    elif language:
        query = query.where(Track.language == language)
    if genre:
        children = list(
            session.scalars(select(Genre.id).where(Genre.dominant == genre))
        )
        query = query.where(
            or_(
                Track.genre_id.in_([genre] + children),
                Track.suggestions.cast(Text).contains(json.dumps(genre)),
            )
        )
    return query.order_by(Track.imported_at.desc(), Track.title, Track.uri)


def spreadsheet_text(value):
    """Conserva texto como texto ao abrir o CSV em uma planilha."""
    text = str(value or "").replace("\x00", "")
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(
        ("=", "+", "-", "@", "\ufeff")
    ):
        return "'" + text
    return text


def catalog_csv(session, **filters):
    genres = {item.id: item for item in session.scalars(select(Genre))}
    decisions = {
        item.track_uri: item for item in session.scalars(select(CatalogDecision))
    }
    taxonomy_revision = revision(session)["taxonomy"]
    output = StringIO(newline="")
    writer = csv.writer(output, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "URI",
            "Música",
            "Artistas",
            "Álbum",
            "Idioma",
            "Gênero principal",
            "Subgênero",
            "Classificação",
            "Precisa de revisão",
            "Sugestões",
            "Motivo",
            "Data de lançamento",
            "Origem da data",
            "Elegível para sincronização",
            "Revisada em",
            "Decisão fixada",
            "Versão do classificador",
            "Assinatura da decisão",
        ]
    )
    for track in session.scalars(catalog_query(session, **filters)):
        decision = decisions.get(track.uri)
        genre = genres.get(track.genre_id)
        parent = genres.get(genre.dominant) if genre and genre.dominant else genre
        date_source = (
            "Correção manual"
            if track.manual_date
            else "Gravação"
            if track.recording_date
            else "Álbum · provisória"
            if track.album_date
            else "Desconhecida"
        )
        writer.writerow(
            map(
                spreadsheet_text,
                [
                    track.uri,
                    track.title,
                    track.artist_names,
                    track.album,
                    LANGUAGES.get(track.language, track.language),
                    parent.name if parent else "",
                    genre.name if genre and genre.dominant else "",
                    CLASSIFICATION_LABELS.get(track.status, track.status),
                    "Não" if catalogued(track, genres, taxonomy_revision) else "Sim",
                    " · ".join(
                        genres[key].name for key in track.suggestions if key in genres
                    ),
                    track.reason,
                    track.release_date,
                    date_source,
                    "Sim" if publicable(track, genres, taxonomy_revision) else "Não",
                    track.reviewed_at,
                    "Manual"
                    if track.status == "confirmed"
                    else "Sim"
                    if decision
                    else "Não",
                    decision.engine_version if decision else "",
                    decision.input_hash if decision else "",
                ],
            )
        )
    # BOM e ponto e vírgula facilitam a abertura nas planilhas em português.
    return "\ufeff" + output.getvalue()
