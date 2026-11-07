"""Fictional portfolio data. Run only with DEMO_MODE=1 and an empty demo volume."""

import json
import os

from .db import connect, init_db, replace_import
from .rules import all_membership_rule


def seed():
    if os.getenv("DEMO_MODE") != "1":
        raise SystemExit("Defina DEMO_MODE=1 e use um volume separado antes de criar dados fictícios.")
    init_db()
    with connect() as db:
        if db.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]:
            raise SystemExit("O banco de demonstração já contém faixas; nenhuma alteração foi feita.")
        for slug, name, kind, a, b, dominant in [
            ("funk", "Funk", "primary", None, None, None),
            ("sertanejo", "Sertanejo", "primary", None, None, None),
            ("pop", "Pop", "primary", None, None, None),
            ("funknejo", "Funknejo", "subgenre", "funk", "sertanejo", "sertanejo")]:
            db.execute("INSERT INTO genres(slug,name,kind,parent_a,parent_b,dominant_parent) VALUES(?,?,?,?,?,?)",
                       (slug, name, kind, a, b, dominant))
        specs = [
            ("Horizonte de Papel", "Lia Vale", "2021-04-12", "pop", "internacional", "en", []),
            ("Rua de Verão", "Banda Aurora", "2022-03-11", "funk", "brasileira", "pt", []),
            ("Poeira e Neon", "Nina Costa", "2023-01-20", "sertanejo", "brasileira", "pt", ["funknejo"]),
            ("Tempo de Voltar", "Duo Ipê", "2024-02-16", "sertanejo", "brasileira", "pt", []),
            ("Cidade em Festa", "Lia Vale", "2024-08-09", "pop", "brasileira", "pt", []),
            ("Poeira e Neon (Remix)", "Nina Costa", "2025-01-10", "sertanejo", "brasileira", "pt", ["funknejo"]),
            ("Outra Estação", "Grupo Mar", "2019-06-14", "pop", "latina", "es", []),
            ("Maré Alta", "Banda Aurora", "2020-09-18", "funk", "brasileira", "pt", []),
            ("Noite Clara", "Duo Ipê", "2025-04-04", "sertanejo", "brasileira", "pt", []),
            ("Farol", "Grupo Mar", "2025-07-21", "pop", "internacional", "en", []),
            ("Ponte", "Lia Vale", "2023-10-06", "pop", "mista", "mul", []),
            ("Passo Certo", "Banda Aurora", "2026-02-13", "funk", "brasileira", "pt", []),
        ]
        records, sources = {}, []
        for i, (name, artist, date, genre, region, language, subs) in enumerate(specs):
            uri = f"spotify:track:demo{i:03d}"
            records[uri] = {"spotify_uri": uri, "name": name, "artist": artist,
                            "album": "Coleção fictícia", "isrc": None, "album_release_date": date,
                            "release_precision": "day", "version_type": "remix" if "Remix" in name else "original",
                            "publish_excluded": 0}
            sources.append({"track_uri": uri, "kind": "liked" if i < 4 else "playlist",
                            "source_id": "" if i < 4 else "demo-source", "source_name": "Curtidas fictícias" if i < 4 else "Biblioteca fictícia",
                            "added_at": f"2026-03-{i + 1:02d}T12:00:00Z", "ordinal": i})
        replace_import(db, records, sources, ["demo-source"])
        for i, (_, _, _, genre, region, language, subs) in enumerate(specs):
            db.execute("""UPDATE tracks SET primary_genre=?,region=?,language=?,subgenres_json=?,status='confirmed'
                WHERE spotify_uri=?""", (genre, region, language, json.dumps(subs), f"spotify:track:demo{i:03d}"))
        for slug, name in [("funk", "Funk"), ("sertanejo", "Sertanejo"), ("pop", "Pop"), ("funknejo", "Funknejo")]:
            db.execute("INSERT INTO smart_playlists(name,description,rule_json) VALUES(?,?,?)",
                       (name, "Demonstração com dados fictícios", json.dumps(all_membership_rule(slug))))
    print("Catálogo fictício criado. Abra http://127.0.0.1:8001")


if __name__ == "__main__":
    seed()
