"""Visão geral, ficha e exportação somente de leitura dos dados enriquecidos."""

from collections import defaultdict
from datetime import datetime, timezone
import csv
from io import StringIO
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import Text, func, or_, select

from app.catalog import CLASSIFICATION_LABELS, catalog_query, spreadsheet_text
from app.db import revision
from app.enrichment_view import (
    COLUMNS,
    FIELD_GROUPS,
    GROUPS,
    MISSING,
    PRESETS,
    SOURCE_STATES,
    build_row,
    display,
    make_cells,
    source_matches,
    timestamp,
)
from app.models import (
    CatalogDecision,
    Evidence,
    Genre,
    Origin,
    SourceAttempt,
    Track,
    LanguageDecision,
)
from app.providers import PROVIDERS, PROVIDER_NAMES
from app.taxonomy import normalize

SORTS = {
    "title": "Nome da música",
    "missing": "Mais campos de identificação ausentes",
    "coverage": "Menor cobertura dos serviços",
    "updated": "Consulta mais recente",
}


def enrichment_routes(service, render):
    router, db = APIRouter(), service.db

    def load(session, query, *, detailed=False):
        tracks = list(session.scalars(query))
        if not tracks:
            return []
        uris = {track.uri for track in tracks}
        track_ids = query.with_only_columns(Track.uri).order_by(None)
        evidence, attempts = defaultdict(list), defaultdict(list)
        for item in session.scalars(
            select(Evidence).where(Evidence.track_uri.in_(track_ids))
        ):
            if item.track_uri in uris:
                evidence[item.track_uri].append(item)
        latest = (
            select(func.max(SourceAttempt.id))
            .where(SourceAttempt.track_uri.in_(track_ids))
            .group_by(SourceAttempt.track_uri, SourceAttempt.provider)
        )
        for item in session.scalars(
            select(SourceAttempt).where(SourceAttempt.id.in_(latest))
        ):
            if item.track_uri in uris:
                attempts[item.track_uri].append(item)
        genres = {genre.id: genre for genre in session.scalars(select(Genre))}
        decisions = {
            item.track_uri: item
            for item in session.scalars(
                select(CatalogDecision).where(CatalogDecision.track_uri.in_(track_ids))
            )
            if item.track_uri in uris
        }
        version = revision(session)["taxonomy"]
        languages = {
            x.track_uri: x
            for x in session.scalars(
                select(LanguageDecision).where(
                    LanguageDecision.track_uri.in_(track_ids)
                )
            )
        }
        as_of = datetime.now(timezone.utc)
        return [
            build_row(
                track,
                evidence[track.uri],
                attempts[track.uri],
                genres,
                version,
                decisions.get(track.uri),
                language_decision=languages.get(track.uri),
                as_of=as_of,
                detailed=detailed,
                render_cells=detailed,
            )
            for track in tracks
        ]

    def selection(session, q, status, source, provider, result, missing, sort):
        if (
            status not in {"", "review", *CLASSIFICATION_LABELS}
            or provider not in {"", *PROVIDERS}
            or result not in SOURCE_STATES
            or missing not in MISSING
            or sort not in SORTS
        ):
            raise ValueError("Filtro de dados enriquecidos inválido.")
        query = catalog_query(session, q=q, status=status, source=source)
        if q:
            # A busca do catálogo já inclui música/artista/álbum; acrescenta identificadores.
            query = catalog_query(session, status=status, source=source).where(
                or_(
                    Track.title.ilike(f"%{q}%"),
                    Track.album.ilike(f"%{q}%"),
                    Track.artists.cast(Text).ilike(f"%{q}%"),
                    Track.uri.ilike(f"%{q}%"),
                    Track.isrc.ilike(f"%{q}%"),
                )
            )
        rows = load(session, query)
        rows = [
            row
            for row in rows
            if (missing == "all" or row["missing"][missing])
            and any(
                source_matches(row["sources"][name], result)
                for name in ([provider] if provider else PROVIDERS)
            )
        ]
        if sort == "missing":
            rows.sort(
                key=lambda row: (
                    -len(row["metadata_missing"]),
                    normalize(row["track"].title),
                    row["track"].uri,
                )
            )
        elif sort == "coverage":
            rows.sort(
                key=lambda row: (
                    row["matched_count"],
                    normalize(row["track"].title),
                    row["track"].uri,
                )
            )
        elif sort == "updated":
            rows.sort(key=lambda row: row["track"].uri)
            rows.sort(key=lambda row: row["updated_key"], reverse=True)
        else:
            rows.sort(key=lambda row: (normalize(row["track"].title), row["track"].uri))
        return rows

    @router.get("/enrichment/export.csv")
    def export(
        q: str = "",
        status: str = "",
        source: str = "",
        provider: str = "",
        result: str = "all",
        missing: str = "all",
        sort: str = "title",
    ):
        with db.session() as session:
            rows = selection(
                session, q, status, source, provider, result, missing, sort
            )
        buffer = StringIO(newline="")
        writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
        writer.writerow([column["label"] for column in COLUMNS])
        writer.writerows(
            [
                spreadsheet_text(display(row["values"].get(column["key"])))
                for column in COLUMNS
            ]
            for row in rows
        )
        return Response(
            "\ufeff" + buffer.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="genrefi-dados-enriquecidos.csv"'
            },
        )

    @router.get("/enrichment")
    def overview(
        request: Request,
        q: str = "",
        status: str = "",
        source: str = "",
        provider: str = "",
        result: str = "all",
        missing: str = "all",
        sort: str = "title",
        page: int = 1,
    ):
        with db.session() as session:
            rows = selection(
                session, q, status, source, provider, result, missing, sort
            )
            source_options = list(
                session.execute(
                    select(Origin.source_id, Origin.source_name)
                    .group_by(Origin.source_id)
                    .order_by(Origin.source_name)
                )
            )
        total = len(rows)
        page = max(1, min(page, max(1, (total + 49) // 50)))
        selected_rows = rows[(page - 1) * 50 : page * 50]
        for row in selected_rows:
            row["cells"] = make_cells(row["values"], row["origins"])
        filters = {
            "q": q,
            "status": status,
            "source": source,
            "provider": provider,
            "result": result,
            "missing": missing,
            "sort": sort,
        }
        return render(
            request,
            "enrichment.html",
            rows=selected_rows,
            total=total,
            page=page,
            columns=COLUMNS,
            column_groups=GROUPS,
            presets=PRESETS,
            visible_columns=PRESETS["summary"]["columns"],
            selected=filters,
            query_string=urlencode(filters),
            source_options=source_options,
            providers=PROVIDER_NAMES,
            source_states=SOURCE_STATES,
            missing_options=MISSING,
            sort_options=SORTS,
            metadata_missing=sum(bool(row["metadata_missing"]) for row in rows),
            failed=sum(row["failed"] for row in rows),
            conflicting=sum(bool(row["conflicts"]) for row in rows),
        )

    @router.get("/enrichment/details")
    def details(request: Request, uri: str):
        with db.session() as session:
            rows = load(session, select(Track).where(Track.uri == uri), detailed=True)
            if not rows:
                raise ValueError("Música não encontrada no catálogo importado.")
            row = rows[0]
            origins = list(
                session.scalars(
                    select(Origin)
                    .where(Origin.track_uri == uri)
                    .order_by(Origin.source_name)
                )
            )
            attempts = list(
                session.scalars(
                    select(SourceAttempt)
                    .where(SourceAttempt.track_uri == uri)
                    .order_by(SourceAttempt.id.desc())
                    .limit(30)
                )
            )
        spotify = re.fullmatch(r"spotify:track:([A-Za-z0-9]{22})", uri)
        return render(
            request,
            "enrichment_detail.html",
            row=row,
            field_groups=FIELD_GROUPS,
            column_groups=GROUPS,
            origins=origins,
            attempts=attempts,
            display_time=timestamp,
            spotify_id=spotify[1] if spotify else None,
        )

    return router
