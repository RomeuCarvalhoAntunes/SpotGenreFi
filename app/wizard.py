"""Contexto e retomada da análise; não consulta serviços externos."""

import hashlib
import json
import re

from sqlalchemy import select

from app.analysis import selected_tracks
from app.db import get_setting, set_setting
from app.models import Origin, Track, CalibrationSample
from app.navigation import ANALYSIS_STEPS

STEPS = {key: path for key, path, _ in ANALYSIS_STEPS}


def selection_key(selection):
    return hashlib.sha256(
        json.dumps(selection, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def context(session):
    selection = get_setting(session, "analysis_wizard_selection")
    if selection is None:
        return {
            "selected": False,
            "total": 0,
            "spotify": 0,
            "local": 0,
            "names": [],
            "key": "",
        }
    rows = list(
        session.execute(selected_tracks(select(Track.uri, Track.local), selection))
    )
    local = sum(
        bool(is_local or uri.startswith("spotify:local:")) for uri, is_local in rows
    )
    if "uris" in selection:
        names = ["Catálogo importado selecionado"]
    else:
        ids = sorted(set(selection.get("playlists", [])))
        available = get_setting(session, "available_playlists", {"items": []}).get(
            "items", []
        )
        names_by_id = {i["id"]: i["name"] for i in available}
        names_by_id.update(
            {
                key: name
                for key, name in session.execute(
                    select(Origin.source_id, Origin.source_name).distinct()
                )
                if key not in names_by_id
            }
        )
        names = (["Músicas curtidas"] if selection.get("liked") else []) + [
            names_by_id.get(key, "Playlist importada") for key in ids
        ]
    return {
        "selected": True,
        "total": len(rows),
        "spotify": len(rows) - local,
        "local": local,
        "names": names,
        "key": selection_key(selection),
    }


def remember(session, step, path):
    selection = get_setting(session, "analysis_wizard_selection")
    if step not in STEPS or step == "library" or selection is None:
        return
    target = (
        path
        if step == "calibration" and re.fullmatch(r"/calibration/[0-9]+", path)
        else STEPS[step]
    )
    position = {"path": target, "selection": selection_key(selection)}
    if get_setting(session, "analysis_wizard_position") != position:
        set_setting(session, "analysis_wizard_position", position)


def resume_path(session):
    selection = get_setting(session, "analysis_wizard_selection")
    if selection is None:
        return "/library"
    position = get_setting(session, "analysis_wizard_position", {})
    if not isinstance(position, dict):
        return "/analysis"
    path = position.get("path", "")
    if not isinstance(path, str):
        return "/analysis"
    if position.get("selection") == selection_key(selection) and (
        path in STEPS.values() or re.fullmatch(r"/calibration/[0-9]+", path)
    ):
        if (
            re.fullmatch(r"/calibration/[0-9]+", path)
            and session.get(CalibrationSample, int(path.rsplit("/", 1)[1])) is None
        ):
            return "/calibration"
        return path
    return "/analysis"
