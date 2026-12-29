"""Gestão de rascunhos e simulações de tags, sem ativar regras do catálogo."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlencode
import uuid

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.classifier import classify
from app.db import get_setting, revision, set_setting
from app.models import CatalogDecision, Evidence, Genre, Preview, Track, utcnow
from app.tag_mapping import (
    DRAFT_KEY,
    MODES,
    STATES,
    default_rule,
    inventory,
    validate_rule,
)
from app.taxonomy import normalize
from app.domain import eligible
from app.track_data import album_images
from app.tag_families import family_for
from app.tag_policy import TAG_USES


def tag_mapping_routes(service, render, redirect):
    router, db = APIRouter(), service.db

    def data(session):
        genres = {item.id: item for item in session.scalars(select(Genre))}
        tracks = list(session.scalars(select(Track)))
        evidence = list(session.scalars(select(Evidence)))
        drafts = get_setting(session, DRAFT_KEY, {})
        rows = inventory(tracks, evidence, genres, drafts)
        return genres, tracks, evidence, drafts, rows

    @router.get("/tag-mappings")
    def home(
        request: Request,
        q: str = "",
        state: str = "all",
        scope: str = "recording",
        page: int = 1,
        use: str = "all",
    ):
        if (
            state not in STATES
            or scope not in {"recording", "context"}
            or use not in TAG_USES
        ):
            raise ValueError("Filtro de tags inválido.")
        with db.session() as session:
            genres, tracks, evidence, drafts, rows = data(session)
        direct = [row for row in rows.values() if row["recording"]]
        query = normalize(q)

        def search_text(row):
            keys = (
                set(row["existing"])
                | set(row["family_targets"])
                | set((row["research"] or {}).get("genre_targets", []))
                | set((row["draft"] or {}).get("genre_ids", []))
            )
            return normalize(
                row["tag"]
                + " "
                + " ".join(genres[key].name for key in keys if key in genres)
            )

        items = [
            row
            for row in rows.values()
            if (
                row["recording"] or row["draft"]
                if scope == "recording"
                else row["release"] or row["artist"]
            )
            and (state == "all" or row["state"] == state)
            and (use == "all" or row["use"] == use)
            and query in search_text(row)
        ]
        items.sort(
            key=lambda row: (
                -(
                    len(row["recording"])
                    if scope == "recording"
                    else len(row["release"] | row["artist"])
                ),
                row["tag"],
            )
        )
        total = len(items)
        page = max(1, min(page, max(1, (total + 49) // 50)))
        return render(
            request,
            "tag_mappings.html",
            rows=items[(page - 1) * 50 : page * 50],
            total=total,
            page=page,
            q=q,
            selected_state=state,
            selected_scope=scope,
            states=STATES,
            uses=TAG_USES,
            selected_use=use,
            query_string=urlencode(
                {"q": q, "state": state, "scope": scope, "use": use}
            ),
            direct_tags=len(direct),
            direct_tracks=(
                len(set().union(*(row["recording"] for row in direct))) if direct else 0
            ),
            drafts_count=sum(row["draft"] is not None for row in rows.values()),
        )

    @router.get("/tag-mappings/details")
    def details(request: Request, tag: str, scope: str = "recording", page: int = 1):
        tag = normalize(tag)
        if scope not in {"recording", "context"}:
            raise ValueError("Origem de tag inválida.")
        with db.session() as session:
            genres, tracks, evidence, drafts, rows = data(session)
            row = rows.get(tag)
            if row is None:
                raise ValueError(
                    "Esta tag não aparece nas evidências disponíveis do catálogo."
                )
            rule = default_rule(tag, row, genres)
            uris = (
                row["recording"]
                if scope == "recording"
                else row["release"] | row["artist"]
            )
            items = sorted(
                (track for track in tracks if track.uri in uris),
                key=lambda track: (normalize(track.title), track.uri),
            )
            page = max(1, min(page, max(1, (len(items) + 49) // 50)))
            selected = items[(page - 1) * 50 : page * 50]
            images = album_images(session, [track.uri for track in selected])
        return render(
            request,
            "tag_mapping.html",
            tag_row=row,
            rule=rule,
            modes=MODES,
            rows=selected,
            images=images,
            total=len(items),
            page=page,
            scope=scope,
        )

    async def form_rule(request):
        form = await request.form()
        rule = {
            "tag": form.get("tag", ""),
            "mode": form.get("mode", ""),
            "genre_ids": form.getlist("genre_ids"),
            "languages": form.getlist("languages"),
            "note": form.get("note", ""),
        }
        return form, rule

    @router.post("/tag-mappings/save")
    async def save(request: Request):
        form, proposed = await form_rule(request)

        def apply():
            with service.reviewing(), db.session() as session:
                genres = {item.id: item for item in session.scalars(select(Genre))}
                rule = validate_rule(proposed, genres)
                drafts = dict(get_setting(session, DRAFT_KEY, {}))
                old = drafts.get(rule["tag"], {})
                if old.get("revision", 0) != int(form.get("revision", "0")):
                    raise ValueError(
                        "Este rascunho mudou em outra tela. Atualize antes de salvar."
                    )
                drafts[rule["tag"]] = {
                    **rule,
                    "revision": old.get("revision", 0) + 1,
                    "updated_at": utcnow(),
                }
                set_setting(session, DRAFT_KEY, drafts)
                return rule["tag"]

        tag = await run_in_threadpool(apply)
        return redirect(
            "/tag-mappings/details?" + urlencode({"tag": tag}),
            "Rascunho salvo. As regras ativas e as classificações foram preservadas.",
        )

    @router.post("/tag-mappings/preview")
    async def prepare(request: Request):
        form, proposed = await form_rule(request)

        def apply():
            with service.reviewing(), db.session() as session:
                genres = {item.id: item for item in session.scalars(select(Genre))}
                rule = validate_rule(proposed, genres)
                item = Preview(
                    id=uuid.uuid4().hex,
                    kind="tag_mapping",
                    revision=revision(session)["number"],
                    payload={"rule": rule},
                )
                session.add(item)
                return item.id

        preview_id = await run_in_threadpool(apply)
        return redirect("/tag-mappings/preview/" + preview_id)

    @router.post("/tag-mappings/discard")
    async def discard(request: Request):
        form = await request.form()
        tag = normalize(form.get("tag", ""))

        def apply():
            with service.reviewing(), db.session() as session:
                drafts = dict(get_setting(session, DRAFT_KEY, {}))
                old = drafts.get(tag)
                if old is None or old["revision"] != int(form.get("revision", "0")):
                    raise ValueError(
                        "Este rascunho mudou em outra tela. Atualize antes de descartar."
                    )
                del drafts[tag]
                set_setting(session, DRAFT_KEY, drafts)

        await run_in_threadpool(apply)
        return redirect(
            "/tag-mappings/details?" + urlencode({"tag": tag}),
            "Rascunho descartado. Os critérios existentes foram preservados.",
        )

    @router.post("/tag-mappings/catalog-family")
    async def catalog_family(request: Request):
        form = await request.form()
        tag = normalize(form.get("tag", ""))
        family = family_for(tag)
        if family is None:
            raise ValueError("Esta tag não possui uma família ativa.")

        def apply():
            with service.reviewing():
                with db.session() as session:
                    genres, tracks, evidence, drafts, rows = data(session)
                    uris = set().union(
                        *(
                            row["recording"]
                            for row in rows.values()
                            if row["family"] and row["family"]["id"] == family["id"]
                        )
                    )
                return service.classify_cached({"uris": sorted(uris)}, seal=True)

        summary = await run_in_threadpool(apply)
        return redirect(
            "/tag-mappings/details?" + urlencode({"tag": tag}),
            f"Família {family['name']}: {summary['evaluated']} faixas avaliadas; {summary['fixed']} decisões fixadas ou preservadas; {summary['changed']} atualizadas. Sem novas consultas.",
        )

    @router.get("/tag-mappings/preview/{preview_id}")
    def preview(request: Request, preview_id: str, page: int = 1):
        as_of = datetime.now(timezone.utc)
        with db.session() as session:
            item = service._load_preview(
                session, preview_id, "tag_mapping", check_revision=False
            )
            rule = item.payload["rule"]
            genres, tracks, evidence, drafts, rows = data(session)
            validate_rule(rule, genres)
            fixed = {
                saved.track_uri for saved in session.scalars(select(CatalogDecision))
            }
            row = rows.get(rule["tag"])
            uris = row["recording"] if row else set()
            by_track = defaultdict(list)
            for entry in evidence:
                if entry.track_uri in uris:
                    by_track[entry.track_uri].append(entry)
            results, counts = [], Counter()
            for track in sorted(
                (track for track in tracks if track.uri in uris),
                key=lambda track: (normalize(track.title), track.uri),
            ):
                decision = None
                if track.status == "confirmed" or track.uri in fixed:
                    outcome = "preserved"
                elif (
                    track.language in {"und", "mul", "pt"} and rule["mode"] != "ignore"
                ):
                    outcome = "language"
                elif rule["mode"] != "ignore" and (
                    (rule["languages"] and track.language not in rule["languages"])
                    or (
                        rule["genre_ids"]
                        and not any(
                            eligible(genres[key], track.language)
                            for key in rule["genre_ids"]
                        )
                    )
                ):
                    outcome = "ineligible"
                else:
                    candidate = SimpleNamespace(
                        **{
                            **track.__dict__,
                            "manual_language": track.manual_language
                            or (
                                track.language
                                if track.language not in {"und", "mul", "pt"}
                                else ""
                            ),
                        }
                    )
                    decision = classify(
                        candidate,
                        by_track[track.uri],
                        genres,
                        as_of=as_of,
                        tag_mappings=[rule],
                    )
                    outcome = (
                        "ignored"
                        if rule["mode"] == "ignore"
                        else "automatic" if decision.status == "automatic" else "review"
                    )
                counts[outcome] += 1
                results.append(
                    {"track": track, "outcome": outcome, "decision": decision}
                )
            total = len(results)
            page = max(1, min(page, max(1, (total + 49) // 50)))
            selected = results[(page - 1) * 50 : page * 50]
            images = album_images(session, [entry["track"].uri for entry in selected])
        labels = {
            "preserved": "Decisão fixada ou manual preservada",
            "language": "Aguarda idioma definido",
            "ineligible": "Idioma fora da condição",
            "automatic": "Resultado automático na simulação",
            "review": "Permanece em revisão",
            "ignored": "Tag ignorada na simulação",
        }
        return render(
            request,
            "tag_mapping_preview.html",
            preview=item,
            rule=rule,
            rows=selected,
            total=total,
            page=page,
            counts=counts,
            outcome_labels=labels,
            images=images,
        )

    return router
