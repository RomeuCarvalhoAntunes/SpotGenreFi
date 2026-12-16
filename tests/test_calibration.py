"""Entradas de domínio e banco temporário; nenhuma API ou cliente substituído."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.calibration import Calibration, is_reference
from fastapi.testclient import TestClient
from tests.test_review_routes import csrf
from app.config import Settings
from app.db import bump, revision
from app.main import create_app
from app.models import CalibrationItem, CalibrationSample, Evidence, Proposal, Track
from app.taxonomy import REFERENCES
from app.track_data import recording_key


def domain_catalog(db):
    # Classificações e sinais explícitos para testar o algoritmo. Não representam
    # catálogo do Spotify e nunca são carregados pela aplicação do usuário.
    with db.session() as session:
        for index in range(52):
            uri = f"local:case:{index:02}"
            session.add(
                Track(
                    uri=uri,
                    title=f"Domain case {index}",
                    artists=[{"name": f"Credit {index}"}],
                    status="confirmed",
                    genre_id="mpb",
                    language="pt-BR",
                    manual_language="pt-BR",
                    local=False,
                )
            )
            session.flush()
            session.add(
                Evidence(
                    track_uri=uri,
                    provider="domain-input",
                    payload={
                        "matched": True,
                        "tags": ["editorial signal"],
                        "language": "en",
                        "_identity": recording_key(session.get(Track, uri)),
                    },
                )
            )


def label_all(calibration, sample_id, wrong_validation=False):
    calibration.freeze(sample_id)
    with calibration.db.session() as session:
        items = list(
            session.scalars(
                select(CalibrationItem).where(CalibrationItem.sample_id == sample_id)
            )
        )
    for item in items:
        calibration.label(
            sample_id,
            item.id,
            "rock-int"
            if wrong_validation and item.partition == "validation"
            else "pop-int",
            "en",
        )


def test_sample_evaluation_and_approval_preserve_manual_catalog(tmp_path):
    app = create_app(Settings(tmp_path))
    calibration = Calibration(app.state.service)
    domain_catalog(calibration.db)
    sample_id = calibration.create()
    with calibration.db.session() as session:
        items = list(
            session.scalars(
                select(CalibrationItem).where(CalibrationItem.sample_id == sample_id)
            )
        )
        assert len(items) == 50
        assert sum(item.partition == "validation" for item in items) == 20
        all_tracks = list(session.scalars(select(Track)))
        replacement = next(
            track
            for track in all_tracks
            if track.uri not in {item.track_uri for item in items}
        )
    calibration.replace(sample_id, items[0].id, replacement.uri)
    label_all(calibration, sample_id)
    with pytest.raises(ValueError):
        calibration.replace(sample_id, items[0].id, items[1].track_uri)
    assert calibration.generate(sample_id) == 1
    with calibration.db.session() as session:
        proposal = session.scalar(select(Proposal))
        before_version = revision(session)["number"]
    trial_id = calibration.evaluate(sample_id, proposal.id)
    with calibration.db.session() as session:
        trial, valid = calibration.latest(session, proposal.id)
        assert valid and trial.eligible
        assert trial.baseline["automatic"] == 0
        assert trial.candidate["automatic"] == 20
        assert trial.candidate["errors"] == 0
        assert len(trial.details) == 20
    with TestClient(app) as client:
        token = csrf(client)
        impact = client.get(f"/proposals/{proposal.id}")
        assert impact.status_code == 200
        assert "Comparação das 20 gravações" in impact.text
        assert "Elegível para sua aprovação" in impact.text
        rejected = client.post(
            f"/proposals/{proposal.id}/approve",
            data={
                "csrf": token,
                "revision": str(before_version - 1),
                "trial_id": str(trial_id),
            },
        )
        assert rejected.status_code == 400
    calibration.approve(proposal.id, before_version, trial_id)
    with calibration.db.session() as session:
        assert all(
            track.genre_id == "mpb"
            and track.status == "confirmed"
            and track.manual_language == "pt-BR"
            for track in session.scalars(select(Track))
        )
        assert revision(session)["number"] > before_version
    calibration.db.engine.dispose()


def test_wrong_holdout_or_stale_evaluation_cannot_promote(tmp_path):
    app = create_app(Settings(tmp_path))
    calibration = Calibration(app.state.service)
    domain_catalog(calibration.db)
    sample_id = calibration.create()
    label_all(calibration, sample_id, wrong_validation=True)
    assert calibration.generate(sample_id) == 1
    with calibration.db.session() as session:
        proposal = session.scalar(select(Proposal))
        version = revision(session)["number"]
    trial_id = calibration.evaluate(sample_id, proposal.id)
    with calibration.db.session() as session:
        trial, valid = calibration.latest(session, proposal.id)
        assert valid and not trial.eligible
        assert trial.candidate["errors"] == 20
    with pytest.raises(ValueError):
        calibration.approve(proposal.id, version, trial_id)
    with calibration.db.session() as session:
        for item in session.scalars(
            select(CalibrationItem).where(CalibrationItem.sample_id == sample_id)
        ):
            item.genre_id = "pop-int"
        session.get(CalibrationSample, sample_id).labels_revision += 1
    trial_id = calibration.evaluate(sample_id, proposal.id)
    with calibration.db.session() as session:
        trial, valid = calibration.latest(session, proposal.id)
        assert valid and trial.eligible
        bump(session)
    with pytest.raises(ValueError):
        calibration.approve(proposal.id, version, trial_id)
    calibration.db.engine.dispose()


def test_incomplete_sample_and_fixed_references_are_excluded(tmp_path):
    app = create_app(Settings(tmp_path))
    calibration = Calibration(app.state.service)
    with pytest.raises(ValueError):
        calibration.create()
    domain_catalog(calibration.db)
    sample_id = calibration.create()
    calibration.freeze(sample_id)
    with pytest.raises(ValueError):
        calibration.generate(sample_id)
    for reference in REFERENCES:
        track = SimpleNamespace(
            uri=reference.get("uri", "local:reference"),
            title=reference.get("title", ""),
            artists=[{"name": reference.get("artist", "")}],
        )
        assert is_reference(track)
    calibration.db.engine.dispose()


def test_calibration_web_selection_and_review(tmp_path):
    app = create_app(Settings(tmp_path))
    domain_catalog(app.state.db)
    with TestClient(app) as client:
        token = csrf(client, "/calibration")
        created = client.post(
            "/calibration/create", data={"csrf": token}, follow_redirects=False
        )
        assert created.status_code == 303
        location = created.headers["location"].split("?")[0]
        page = client.get(location)
        assert page.status_code == 200 and "Iniciar revisão" in page.text
        assert client.get(location + "?page=5").status_code == 200
        assert client.post(location + "/start", data={"csrf": token}).status_code == 400
        assert (
            client.post(
                location + "/start", data={"csrf": token, "reviewed_selection": "1"}
            ).status_code
            == 200
        )
        with app.state.db.session() as session:
            item = session.scalar(select(CalibrationItem))
        assert (
            client.post(
                location + "/label/" + str(item.id),
                data={"csrf": token, "genre_id": "pop-int", "language": "pt-BR"},
            ).status_code
            == 400
        )
        response = client.post(
            location + "/label/" + str(item.id),
            data={"csrf": token, "genre_id": "pop-int", "language": "en"},
        )
        assert response.status_code == 200 and "1/50 revisadas" in response.text
        assert (
            client.post(location + "/generate", data={"csrf": token}).status_code == 400
        )
    with app.state.db.session() as session:
        assert session.get(CalibrationItem, item.id).language == "en"
        assert session.get(Track, item.track_uri).genre_id == "mpb"
