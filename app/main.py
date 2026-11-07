import json
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode, urlparse

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .classifier import run_classifier
from .db import active_tracks, audit, connect, init_db, set_setting, setting
from .domain import REGIONS, VERSION_TYPES, parse_json, slugify, valid_partial_date, validate_labels
from .rules import all_membership_rule, validate_rule
from .service import (catalog_status, genre_map, preview_playlist, publish_all_public,
                      publish_private, start_enrichment, start_import, trim_liked)
from .spotify import SpotifyClient, SpotifyError, finish_authorization, new_authorization


HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    init_db()
    with connect() as db:
        if json.loads(setting(db, "import_status", "{}") or "{}").get("state") == "running":
            set_setting(db, "import_status", json.dumps({"state": "interrupted"}))
        if setting(db, "enrichment_worker") == "running":
            set_setting(db, "enrichment_worker", "interrupted")
            db.execute("UPDATE tracks SET enrichment_state='pending' WHERE enrichment_state='working'")
    yield


app = FastAPI(title="Vértice Music", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["fromjson"] = lambda value: parse_json(value, [])


@app.middleware("http")
async def local_origin_guard(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin:
            parsed = urlparse(origin)
            expected = request.url
            if parsed.scheme != expected.scheme or parsed.hostname != expected.hostname or parsed.port != expected.port:
                return JSONResponse({"error": "Origem não autorizada."}, status_code=403)
        elif request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"error": "Origem não autorizada."}, status_code=403)
    return await call_next(request)


def page(request, template, **context):
    return templates.TemplateResponse(request, template, {"request": request,
                                                          "demo_mode": os.getenv("DEMO_MODE") == "1", **context})


def go(path="/", message=None, error=None):
    extra = {k: v for k, v in {"message": message, "error": error}.items() if v}
    return RedirectResponse(path + (("&" if "?" in path else "?") + urlencode(extra) if extra else ""), status_code=303)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    with connect() as db:
        status = catalog_status(db)
        playlists = db.execute("SELECT * FROM smart_playlists ORDER BY name").fetchall()
        total_genres = db.execute("SELECT COUNT(*) FROM genres").fetchone()[0]
        import_status = parse_json(setting(db, "import_status", "{}"), {})
        metrics = parse_json(setting(db, "model_metrics", "{}"), {})
        enrichment = {row["enrichment_state"]: row["n"] for row in db.execute(
            "SELECT enrichment_state,COUNT(*) n FROM tracks GROUP BY enrichment_state")}
        connected = bool(setting(db, "spotify_token"))
        last_import = setting(db, "last_import")
        skipped = parse_json(setting(db, "skipped_playlists", "[]"), [])
        worker_status = setting(db, "enrichment_worker", "idle")
    return page(request, "dashboard.html", status=status, playlists=playlists, total_genres=total_genres,
                import_status=import_status, metrics=metrics, enrichment=enrichment, connected=connected,
                last_import=last_import, skipped=skipped, worker_status=worker_status,
                client_configured=bool(os.getenv("SPOTIFY_CLIENT_ID")))


@app.get("/auth/start")
def auth_start():
    if os.getenv("DEMO_MODE") == "1":
        return go(error="A demonstração fictícia não conecta contas reais.")
    try:
        return RedirectResponse(new_authorization(), status_code=302)
    except SpotifyError as exc:
        return go(error=str(exc))


@app.get("/auth/callback")
def auth_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return go(error="A autorização Spotify foi cancelada.")
    try:
        finish_authorization(code, state)
        return go(message="Conta Spotify conectada.")
    except SpotifyError as exc:
        return go(error=str(exc))


@app.post("/sync")
def sync():
    if os.getenv("DEMO_MODE") == "1":
        return go(error="A demonstração fictícia não sincroniza Spotify.")
    return go(message="Importação iniciada. Atualize esta página para acompanhar." if start_import()
              else "A importação já está em andamento.")


@app.post("/enrich")
def enrich():
    return go(message="Enriquecimento iniciado. Pode continuar usando o painel." if start_enrichment()
              else "O enriquecimento já está em andamento.")


@app.post("/enrich/retry")
def enrich_retry():
    with connect() as db:
        db.execute("UPDATE tracks SET enrichment_state='pending' WHERE enrichment_state IN ('error','unmatched')")
    return go(message="Pendências de enriquecimento prontas para nova tentativa.")


@app.get("/genres", response_class=HTMLResponse)
def genres_page(request: Request):
    with connect() as db:
        genres = [dict(row) for row in db.execute("SELECT * FROM genres ORDER BY kind,name")]
    return page(request, "genres.html", genres=genres)


def _genre_fields(name, kind, parent_a, parent_b, dominant_parent, synonyms, db):
    name = name.strip()
    if not name or kind not in ("primary", "subgenre"):
        raise ValueError("Informe nome e tipo de gênero válidos.")
    all_genres = genre_map(db)
    if kind == "primary":
        parent_a = parent_b = dominant_parent = None
    else:
        if not parent_a or parent_a not in all_genres or all_genres[parent_a]["kind"] != "primary":
            raise ValueError("Escolha um gênero principal de origem.")
        if parent_b and (parent_b == parent_a or parent_b not in all_genres or all_genres[parent_b]["kind"] != "primary"):
            raise ValueError("O segundo gênero de origem deve ser diferente e válido.")
        if dominant_parent not in (parent_a, parent_b):
            raise ValueError("Escolha qual origem domina o subgênero.")
    aliases = [s.strip() for s in synonyms.split(",") if s.strip()]
    return name, kind, parent_a or None, parent_b or None, dominant_parent, json.dumps(aliases, ensure_ascii=False)


@app.post("/genres")
def create_genre(name: str = Form(...), kind: str = Form(...), parent_a: str = Form(""),
                 parent_b: str = Form(""), dominant_parent: str = Form(""), synonyms: str = Form("")):
    try:
        with connect() as db:
            fields = _genre_fields(name, kind, parent_a, parent_b, dominant_parent, synonyms, db)
            slug = slugify(name)
            if not slug:
                raise ValueError("O nome não gerou um identificador válido.")
            db.execute("INSERT INTO genres(slug,name,kind,parent_a,parent_b,dominant_parent,synonyms_json) VALUES(?,?,?,?,?,?,?)",
                       (slug, *fields))
            audit(db, "genre_created", {"slug": slug})
        return go("/genres", message=f"Gênero {name} criado.")
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go("/genres", error=str(exc))


@app.post("/genres/{slug}/update")
def update_genre(slug: str, name: str = Form(...), kind: str = Form(...), parent_a: str = Form(""),
                 parent_b: str = Form(""), dominant_parent: str = Form(""), synonyms: str = Form("")):
    try:
        with connect() as db:
            existing = db.execute("SELECT * FROM genres WHERE slug=?", (slug,)).fetchone()
            if not existing:
                raise ValueError("Gênero não encontrado.")
            if existing["kind"] != kind:
                raise ValueError("O tipo de um gênero existente não pode mudar; crie outro gênero.")
            fields = _genre_fields(name, kind, parent_a, parent_b, dominant_parent, synonyms, db)
            db.execute("""UPDATE genres SET name=?,kind=?,parent_a=?,parent_b=?,dominant_parent=?,synonyms_json=?
                WHERE slug=?""", (*fields, slug))
            db.execute("UPDATE smart_playlists SET last_published_at=NULL")
            audit(db, "genre_updated", {"slug": slug})
        return go("/genres", message="Gênero atualizado.")
    except (ValueError, sqlite3.IntegrityError) as exc:
        return go("/genres", error=str(exc))


@app.post("/genres/{slug}/playlist")
def genre_playlist(slug: str):
    with connect() as db:
        genre = db.execute("SELECT * FROM genres WHERE slug=?", (slug,)).fetchone()
        if not genre:
            return go("/genres", error="Gênero não encontrado.")
        db.execute("INSERT INTO smart_playlists(name,description,rule_json) VALUES(?,?,?)",
                   (genre["name"], "Gerada pelo Vértice Music", json.dumps(all_membership_rule(slug))))
    return go("/smart", message="Playlist inteligente criada como rascunho.")


@app.get("/tracks", response_class=HTMLResponse)
def tracks_page(request: Request, q: str = "", status: str = "", page_no: int = 1):
    page_no = max(page_no, 1)
    with connect() as db:
        where = "EXISTS(SELECT 1 FROM sources s WHERE s.track_uri=t.spotify_uri)"
        params = []
        if q.strip():
            where += " AND (t.name LIKE ? OR t.artist LIKE ?)"
            params.extend([f"%{q.strip()}%"] * 2)
        if status == "pending":
            where += " AND (t.status='pending' OR t.primary_genre IS NULL OR t.region IS NULL OR t.language IS NULL)"
        elif status == "confirmed":
            where += " AND t.status IN ('confirmed','auto')"
        count = db.execute(f"SELECT COUNT(*) FROM tracks t WHERE {where}", params).fetchone()[0]
        rows = db.execute(f"SELECT t.* FROM tracks t WHERE {where} ORDER BY t.name COLLATE NOCASE LIMIT 50 OFFSET ?",
                          (*params, (page_no - 1) * 50)).fetchall()
    context = {"tracks": rows, "q": q, "status": status, "page_no": page_no, "count": count}
    if request.headers.get("HX-Request"):
        return page(request, "_track_table.html", **context)
    return page(request, "tracks.html", **context)


@app.get("/track", response_class=HTMLResponse)
def track_page(request: Request, uri: str):
    with connect() as db:
        track = db.execute("SELECT * FROM tracks WHERE spotify_uri=?", (uri,)).fetchone()
        if not track:
            return go("/tracks", error="Faixa não encontrada.")
        sources = db.execute("SELECT * FROM sources WHERE track_uri=? ORDER BY kind,source_name", (uri,)).fetchall()
        genres = [dict(row) for row in db.execute("SELECT * FROM genres ORDER BY kind,name")]
    return page(request, "track.html", track=track, sources=sources, genres=genres,
                regions=REGIONS, versions=VERSION_TYPES)


@app.post("/track/save")
async def track_save(request: Request):
    form = await request.form()
    uri = str(form.get("uri") or "")
    primary = str(form.get("primary_genre") or "")
    secondary = [str(s) for s in form.getlist("secondary_genres")]
    subgenres = [str(s) for s in form.getlist("subgenres")]
    language = str(form.get("language") or "").strip().lower()
    region = str(form.get("region") or "")
    version = str(form.get("version_type") or "")
    release_override = str(form.get("release_date_override") or "").strip()
    excluded = int(form.get("publish_excluded") == "on")
    try:
        if region and region not in REGIONS or version and version not in VERSION_TYPES:
            raise ValueError("Região ou versão inválida.")
        if not valid_partial_date(release_override):
            raise ValueError("Data deve estar no formato AAAA, AAAA-MM ou AAAA-MM-DD.")
        with connect() as db:
            if not db.execute("SELECT 1 FROM tracks WHERE spotify_uri=?", (uri,)).fetchone():
                raise ValueError("Faixa não encontrada.")
            if primary:
                validate_labels(primary, secondary, subgenres, genre_map(db))
            elif secondary or subgenres:
                raise ValueError("Escolha o gênero principal antes dos demais.")
            status = "confirmed" if primary and language and region and version else "pending"
            db.execute("""UPDATE tracks SET primary_genre=?,secondary_genres_json=?,subgenres_json=?,
                language=?,region=?,version_type=?,release_date_override=?,publish_excluded=?,status=?
                WHERE spotify_uri=?""",
                (primary or None, json.dumps(secondary), json.dumps(subgenres), language or None, region or None,
                 version or None, release_override or None, excluded, status, uri))
            db.execute("UPDATE smart_playlists SET last_published_at=NULL")
            audit(db, "track_labeled", {"uri": uri, "status": status})
        return go("/track?" + urlencode({"uri": uri}), message="Classificação salva.")
    except ValueError as exc:
        return go("/track?" + urlencode({"uri": uri}), error=str(exc))


@app.post("/track/accept")
def track_accept(uri: str = Form(...)):
    try:
        with connect() as db:
            track = db.execute("SELECT * FROM tracks WHERE spotify_uri=?", (uri,)).fetchone()
            if not track or not track["suggested_primary"]:
                raise ValueError("Não há sugestão para esta faixa.")
            primary = track["suggested_primary"]
            secondary = parse_json(track["suggested_secondaries_json"], [])
            subgenres = parse_json(track["suggested_subgenres_json"], [])
            validate_labels(primary, secondary, subgenres, genre_map(db))
            status = "confirmed" if track["language"] and track["region"] and track["version_type"] else "pending"
            db.execute("""UPDATE tracks SET primary_genre=?,secondary_genres_json=?,subgenres_json=?,status=?
                WHERE spotify_uri=?""", (primary, json.dumps(secondary), json.dumps(subgenres), status, uri))
            db.execute("UPDATE smart_playlists SET last_published_at=NULL")
            audit(db, "suggestion_accepted", {"uri": uri})
        return go("/track?" + urlencode({"uri": uri}), message="Sugestão aceita. Confira idioma e região.")
    except ValueError as exc:
        return go("/track?" + urlencode({"uri": uri}), error=str(exc))


@app.post("/train")
def train():
    with connect() as db:
        result = run_classifier(db)
        if "error" not in result:
            db.execute("UPDATE smart_playlists SET last_published_at=NULL")
    return go(message=result.get("error") or f"Modelo treinado: {result['suggested']} sugestões; {result['auto_accepted']} aceitações automáticas.")


@app.get("/smart", response_class=HTMLResponse)
def smart_page(request: Request):
    with connect() as db:
        playlists = [dict(row) for row in db.execute("SELECT * FROM smart_playlists ORDER BY name")]
        genres = [dict(row) for row in db.execute("SELECT * FROM genres ORDER BY kind,name")]
    return page(request, "smart.html", playlists=playlists, genres=genres)


@app.post("/smart")
def create_smart(name: str = Form(...), description: str = Form(""), rule_json: str = Form(...)):
    try:
        rule = json.loads(rule_json)
        validate_rule(rule)
        with connect() as db:
            cursor = db.execute("INSERT INTO smart_playlists(name,description,rule_json) VALUES(?,?,?)",
                                (name.strip(), description.strip(), json.dumps(rule)))
            audit(db, "smart_created", {"id": cursor.lastrowid})
        return go("/smart", message="Regra criada.")
    except (ValueError, json.JSONDecodeError) as exc:
        return go("/smart", error=str(exc))


@app.get("/smart/{playlist_id}", response_class=HTMLResponse)
def smart_detail(request: Request, playlist_id: int):
    with connect() as db:
        playlist = db.execute("SELECT * FROM smart_playlists WHERE id=?", (playlist_id,)).fetchone()
        if not playlist:
            return go("/smart", error="Playlist não encontrada.")
        matches = preview_playlist(db, playlist)
        genres = [dict(row) for row in db.execute("SELECT * FROM genres ORDER BY kind,name")]
    return page(request, "smart_detail.html", playlist=playlist, matches=matches[:100], count=len(matches), genres=genres)


@app.post("/smart/{playlist_id}/update")
def update_smart(playlist_id: int, name: str = Form(...), description: str = Form(""), rule_json: str = Form(...)):
    try:
        rule = json.loads(rule_json)
        validate_rule(rule)
        with connect() as db:
            if not db.execute("SELECT 1 FROM smart_playlists WHERE id=?", (playlist_id,)).fetchone():
                raise ValueError("Playlist não encontrada.")
            db.execute("""UPDATE smart_playlists SET name=?,description=?,rule_json=?,last_published_at=NULL
                WHERE id=?""", (name.strip(), description.strip(), json.dumps(rule), playlist_id))
            audit(db, "smart_updated", {"id": playlist_id})
        return go(f"/smart/{playlist_id}", message="Regra atualizada. Gere a playlist privada novamente antes de publicar.")
    except (ValueError, json.JSONDecodeError) as exc:
        return go(f"/smart/{playlist_id}", error=str(exc))


@app.post("/smart/{playlist_id}/private")
def private_playlist(playlist_id: int):
    if os.getenv("DEMO_MODE") == "1":
        return go(f"/smart/{playlist_id}", error="A demonstração fictícia não altera Spotify.")
    try:
        count = publish_private(playlist_id)
        return go(f"/smart/{playlist_id}", message=f"Playlist privada sincronizada com {count} faixas.")
    except (ValueError, SpotifyError) as exc:
        return go(f"/smart/{playlist_id}", error=str(exc))


@app.post("/smart/public-all")
def public_all():
    if os.getenv("DEMO_MODE") == "1":
        return go(error="A demonstração fictícia não altera Spotify.")
    try:
        count = publish_all_public()
        return go(message=f"{count} playlists agora estão públicas.")
    except (ValueError, SpotifyError) as exc:
        return go(error=str(exc))


@app.post("/liked/trim")
def trim():
    if os.getenv("DEMO_MODE") == "1":
        return go(error="A demonstração fictícia não altera Spotify.")
    try:
        count = trim_liked()
        return go(message=f"{count} curtidas antigas removidas. Sincronize novamente as playlists privadas antes de publicar.")
    except (ValueError, SpotifyError) as exc:
        return go(error=str(exc))
