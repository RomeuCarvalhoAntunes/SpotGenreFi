"""Calibração editorial com separação fixa entre referências e validação."""

from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import re
from types import SimpleNamespace

from sqlalchemy import select

from app.classifier import classify
from app.db import bump, revision, get_setting
from app.domain import LANGUAGES, eligible
from app.evidence import fresh
from app.models import (
    CalibrationItem,
    CalibrationSample,
    Evidence,
    Genre,
    Proposal,
    RuleTrial,
    Track,
    utcnow,
)
from app.taxonomy import REFERENCES, normalize


def is_reference(track):
    title = re.sub(r"[^a-z0-9]+", " ", normalize(track.title)).strip()
    artists = {normalize(artist.get("name", "")) for artist in track.artists}
    return any(
        reference.get("uri") == track.uri
        or (
            reference.get("title")
            and title == normalize(reference["title"])
            and normalize(reference.get("artist", "")) in artists
        )
        for reference in REFERENCES
    )


def diverse_tracks(tracks):
    """Rodadas por crédito principal reduzem repetição; artistas não definem gêneros."""
    groups = defaultdict(list)
    for track in sorted(
        tracks, key=lambda item: hashlib.sha256(item.uri.encode()).hexdigest()
    ):
        artist = (
            normalize(track.artists[0].get("name", "")) if track.artists else track.uri
        )
        groups[artist].append(track)
    ordered = []
    while groups:
        for key in list(groups):
            ordered.append(groups[key].pop(0))
            if not groups[key]:
                del groups[key]
    return ordered


def genre_copy(genres, proposal):
    changed = dict(genres)
    original = genres[proposal.genre_id]
    values = {
        key: deepcopy(getattr(original, key))
        for key in (
            "id",
            "name",
            "languages",
            "aliases",
            "parents",
            "dominant",
            "archived",
        )
    }
    values["aliases"] = sorted(set(values["aliases"]) | {proposal.alias})
    changed[proposal.genre_id] = SimpleNamespace(**values)
    return changed


def inputs(session):
    genres = {genre.id: genre for genre in session.scalars(select(Genre))}
    evidence = defaultdict(list)
    for item in session.scalars(select(Evidence)):
        evidence[item.track_uri].append(item)
    return genres, evidence


def tags_for(evidence, track=None):
    from app.providers import recording_tags

    return {
        normalize(tag)
        for item in evidence
        if fresh(item, track=track) and item.payload.get("matched")
        for tag in recording_tags(item.payload)
        if isinstance(tag, str) and tag.strip()
    }


def primary(genre_id, genres):
    genre = genres.get(genre_id)
    return (genre.dominant or genre.id) if genre else None


def measure(rows, evidence, genres):
    result = {
        "total": len(rows),
        "automatic": 0,
        "errors": 0,
        "abstentions": 0,
        "primary_correct": 0,
        "subgenre_correct": 0,
        "subgenre_total": 0,
        "full_correct": 0,
        "language_correct": 0,
    }
    details = []
    for item, track in rows:
        # Rótulos de avaliação nunca entram na predição, nem o idioma revisado.
        candidate = SimpleNamespace(
            uri=track.uri,
            title=track.title,
            artists=track.artists,
            manual_language="",
            isrc=track.isrc,
            duration_ms=track.duration_ms,
        )
        decision = classify(candidate, evidence[track.uri], genres)
        automatic = decision.status == "automatic"
        correct_primary = primary(decision.genre_id, genres) == primary(
            item.genre_id, genres
        )
        correct_genre = decision.genre_id == item.genre_id
        correct_language = decision.language == item.language
        correct = correct_genre and correct_language
        result["automatic"] += automatic
        result["abstentions"] += not automatic
        result["errors"] += automatic and not correct
        result["primary_correct"] += automatic and correct_primary
        result["full_correct"] += automatic and correct
        result["language_correct"] += automatic and correct_language
        if genres[item.genre_id].dominant:
            result["subgenre_total"] += 1
            result["subgenre_correct"] += automatic and correct_genre
        details.append(
            {
                "uri": track.uri,
                "title": track.title,
                "expected": item.genre_id,
                "expected_language": item.language,
                "predicted": decision.genre_id,
                "language": decision.language,
                "state": decision.status,
                "correct": bool(automatic and correct),
                "reason": decision.reason,
            }
        )
    return result, details


class Calibration:
    def __init__(self, service):
        self.service, self.db = service, service.db

    def create(self):
        from app.analysis import selected_tracks

        self.service.require_idle()
        with self.db.session() as session:
            tracks = diverse_tracks(
                [
                    track
                    for track in session.scalars(
                        selected_tracks(
                            select(Track).where(
                                Track.local.is_(False), Track.playable.is_(True)
                            ),
                            get_setting(session, "analysis_wizard_selection"),
                        )
                    )
                    if not is_reference(track)
                ]
            )
            if len(tracks) < 50:
                raise ValueError(
                    "Selecione ao menos 50 gravações elegíveis, além das referências fixas, para criar uma amostra. Você pode continuar com os critérios existentes ou ampliar a seleção na Biblioteca."
                )
            sample = CalibrationSample()
            session.add(sample)
            session.flush()
            # A distribuição intercala as duas partições por toda a seleção.
            for index, track in enumerate(tracks[:50]):
                session.add(
                    CalibrationItem(
                        sample_id=sample.id,
                        track_uri=track.uri,
                        partition="validation" if index % 5 in (3, 4) else "training",
                    )
                )
            return sample.id

    def replace(self, sample_id, item_id, uri):
        with self.db.session() as session:
            sample, item = (
                session.get(CalibrationSample, sample_id),
                session.get(CalibrationItem, item_id),
            )
            track = session.get(Track, uri.strip())
            if (
                not sample
                or sample.state != "draft"
                or not item
                or item.sample_id != sample.id
            ):
                raise ValueError(
                    "A composição só pode mudar antes de iniciar a revisão."
                )
            if not track or track.local or not track.playable or is_reference(track):
                raise ValueError(
                    "Escolha a URI de uma gravação importada, disponível e fora das referências fixas."
                )
            if session.scalar(
                select(CalibrationItem.id).where(
                    CalibrationItem.sample_id == sample.id,
                    CalibrationItem.track_uri == track.uri,
                )
            ):
                raise ValueError("Esta faixa já pertence à amostra.")
            item.track_uri = track.uri
            sample.labels_revision += 1

    def freeze(self, sample_id):
        with self.db.session() as session:
            sample = session.get(CalibrationSample, sample_id)
            if not sample or sample.state != "draft":
                raise ValueError("Amostra indisponível para iniciar a revisão.")
            sample.state = "labeling"

    def label(self, sample_id, item_id, genre_id, language):
        with self.db.session() as session:
            sample, item = (
                session.get(CalibrationSample, sample_id),
                session.get(CalibrationItem, item_id),
            )
            genre = session.get(Genre, genre_id)
            if (
                not sample
                or sample.state != "labeling"
                or not item
                or item.sample_id != sample.id
            ):
                raise ValueError(
                    "Inicie a revisão da amostra antes de registrar suas decisões."
                )
            if (
                not genre
                or genre.archived
                or (genre.dominant and session.get(Genre, genre.dominant).archived)
            ):
                raise ValueError("Selecione um gênero e um pai dominante ativos.")
            if (
                language not in LANGUAGES
                or not eligible(genre, language)
                or (language in {"und", "pt", "mul"} and genre.id != "soundtrack")
            ):
                raise ValueError(
                    "Confirme um idioma elegível, incluindo a variante brasileira quando necessário."
                )
            item.genre_id, item.language, item.reviewed_at = (
                genre_id,
                language,
                utcnow(),
            )
            sample.labels_revision += 1
            # Só muda a referência da calibração, nunca a classificação do catálogo.

    def _rows(self, session, sample_id):
        sample = session.get(CalibrationSample, sample_id)
        if not sample or sample.state != "labeling":
            raise ValueError("Inicie uma amostra antes de avaliar critérios.")
        rows = list(
            session.execute(
                select(CalibrationItem, Track)
                .join(Track, Track.uri == CalibrationItem.track_uri)
                .where(CalibrationItem.sample_id == sample.id)
                .order_by(CalibrationItem.id)
            )
        )
        if len(rows) != 50 or any(
            not item.reviewed_at
            or not item.genre_id
            or not item.language
            or is_reference(track)
            for item, track in rows
        ):
            raise ValueError("Revise as 50 faixas antes de gerar ou avaliar critérios.")
        genres, evidence = inputs(session)
        if any(
            item.genre_id not in genres
            or genres[item.genre_id].archived
            or not eligible(genres[item.genre_id], item.language)
            for item, track in rows
        ):
            raise ValueError(
                "Os perfis mudaram. Confira os rótulos da amostra antes de avaliar."
            )
        training = [
            (item, track) for item, track in rows if item.partition == "training"
        ]
        validation = [
            (item, track) for item, track in rows if item.partition == "validation"
        ]
        if len(training) != 30 or len(validation) != 20:
            raise ValueError(
                "A amostra precisa conter 30 referências e 20 faixas de validação."
            )
        return sample, training, validation, genres, evidence

    @staticmethod
    def support(proposal, training, evidence):
        positives, conflicts, artists = [], [], set()
        for item, track in training:
            if proposal.alias in tags_for(evidence[track.uri], track):
                if item.genre_id == proposal.genre_id:
                    positives.append(track.uri)
                    if track.artists:
                        artists.add(normalize(track.artists[0].get("name", "")))
                else:
                    conflicts.append(track.uri)
        return {
            "positives": positives,
            "conflicts": conflicts,
            "distinct_artists": len(artists - {""}),
        }

    def generate(self, sample_id):
        with self.db.session() as session:
            sample, training, validation, genres, evidence = self._rows(
                session, sample_id
            )
            candidates = defaultdict(set)
            artist_names = {
                normalize(artist.get("name", ""))
                for track in session.scalars(select(Track))
                for artist in track.artists
            }
            assigned = {
                normalize(alias) for genre in genres.values() for alias in genre.aliases
            }
            existing = {
                (proposal.alias, proposal.genre_id)
                for proposal in session.scalars(select(Proposal))
            }
            for item, track in training:
                for alias in tags_for(evidence[track.uri], track):
                    candidates[alias].add(item.genre_id)
            count = 0
            for alias, targets in candidates.items():
                if (
                    len(targets) != 1
                    or alias in assigned
                    or alias in artist_names
                    or len(alias) > 120
                ):
                    continue
                genre_id = next(iter(targets))
                if (alias, genre_id) in existing:
                    continue
                proposal = Proposal(alias=alias, genre_id=genre_id, examples=[])
                support = self.support(proposal, training, evidence)
                if (
                    len(support["positives"]) >= 2
                    and support["distinct_artists"] >= 2
                    and not support["conflicts"]
                ):
                    proposal.examples = support["positives"]
                    session.add(proposal)
                    count += 1
            return count

    def evaluate(self, sample_id, proposal_id):
        with self.db.session() as session:
            sample, training, validation, genres, evidence = self._rows(
                session, sample_id
            )
            proposal = session.get(Proposal, proposal_id)
            if (
                not proposal
                or proposal.state != "pending"
                or proposal.genre_id not in genres
                or genres[proposal.genre_id].archived
            ):
                raise ValueError("Escolha um critério pendente e um gênero ativo.")
            support = self.support(proposal, training, evidence)
            baseline, before = measure(validation, evidence, genres)
            candidate, after = measure(
                validation, evidence, genre_copy(genres, proposal)
            )
            candidate["support"] = support
            known_artist = any(
                normalize(artist.get("name", "")) == normalize(proposal.alias)
                for track in session.scalars(select(Track))
                for artist in track.artists
            )
            valid = (
                not known_artist
                and len(support["positives"]) >= 2
                and support["distinct_artists"] >= 2
                and not support["conflicts"]
            )
            trial = RuleTrial(
                sample_id=sample.id,
                proposal_id=proposal.id,
                catalog_revision=revision(session)["number"],
                labels_revision=sample.labels_revision,
                baseline=baseline,
                candidate=candidate,
                details=[
                    {"before": left, "after": right}
                    for left, right in zip(before, after)
                ],
                eligible=valid
                and candidate["automatic"] > 0
                and candidate["errors"] == 0,
            )
            session.add(trial)
            session.flush()
            return trial.id

    def latest(self, session, proposal_id):
        trial = session.scalar(
            select(RuleTrial)
            .where(RuleTrial.proposal_id == proposal_id)
            .order_by(RuleTrial.id.desc())
            .limit(1)
        )
        valid = bool(
            trial
            and trial.catalog_revision == revision(session)["number"]
            and (sample := session.get(CalibrationSample, trial.sample_id))
            and trial.labels_revision == sample.labels_revision
            and datetime.fromisoformat(trial.created_at)
            >= datetime.now(timezone.utc) - timedelta(minutes=30)
        )
        return trial, valid

    def approve(self, proposal_id, expected_revision, trial_id):
        with self.db.session() as session:
            proposal = session.get(Proposal, proposal_id)
            trial, valid = self.latest(session, proposal_id)
            if (
                not proposal
                or proposal.state != "pending"
                or not valid
                or not trial.eligible
                or str(trial.id) != str(trial_id)
                or str(revision(session)["number"]) != str(expected_revision)
            ):
                raise ValueError(
                    "O critério precisa de uma avaliação atual, com automação e sem erros na validação. Avalie novamente antes de aprovar."
                )
            # Recalcular também protege a passagem do prazo de validade das evidências.
            _, training, validation, genres, evidence = self._rows(
                session, trial.sample_id
            )
            candidate, _ = measure(validation, evidence, genre_copy(genres, proposal))
            candidate["support"] = self.support(proposal, training, evidence)
            if (
                candidate != trial.candidate
                or candidate["automatic"] == 0
                or candidate["errors"]
            ):
                raise ValueError(
                    "As evidências mudaram. Refaça a avaliação antes de aprovar."
                )
            self.db.backup()
            genre = session.get(Genre, proposal.genre_id)
            genre.aliases = sorted(set(genre.aliases) | {proposal.alias})
            genre.version += 1
            proposal.state = "approve"
            bump(session, taxonomy=True)
