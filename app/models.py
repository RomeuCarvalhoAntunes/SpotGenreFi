from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Base(DeclarativeBase):
    pass


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


class Genre(Base):
    __tablename__ = "genres"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    languages: Mapped[list] = mapped_column(JSON)
    aliases: Mapped[list] = mapped_column(JSON)
    description: Mapped[str] = mapped_column(Text)
    parents: Mapped[list] = mapped_column(JSON, default=list)
    dominant: Mapped[str | None] = mapped_column(ForeignKey("genres.id"), nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Track(Base):
    __tablename__ = "tracks"
    uri: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    artists: Mapped[list] = mapped_column(JSON, default=list)
    album: Mapped[str] = mapped_column(String(500), default="")
    album_id: Mapped[str] = mapped_column(default="")
    duration_ms: Mapped[int] = mapped_column(default=0)
    isrc: Mapped[str] = mapped_column(default="")
    album_date: Mapped[str] = mapped_column(default="")
    recording_date: Mapped[str] = mapped_column(default="")
    manual_date: Mapped[str] = mapped_column(default="")
    language: Mapped[str] = mapped_column(default="und")
    manual_language: Mapped[str] = mapped_column(default="")
    genre_id: Mapped[str | None] = mapped_column(ForeignKey("genres.id"), nullable=True)
    status: Mapped[str] = mapped_column(default="pending", index=True)
    suggestions: Mapped[list] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(
        Text, default="Aguardando consulta de evidências."
    )
    classification_revision: Mapped[int] = mapped_column(default=0)
    imported_at: Mapped[str] = mapped_column(default=utcnow)
    liked_at: Mapped[str | None] = mapped_column(nullable=True)
    playable: Mapped[bool] = mapped_column(default=True)
    local: Mapped[bool] = mapped_column(default=False)
    review_result: Mapped[str] = mapped_column(default="")
    reviewed_at: Mapped[str | None] = mapped_column(nullable=True)
    classified_at: Mapped[str | None] = mapped_column(nullable=True)

    @property
    def artist_names(self) -> str:
        return ", ".join(a.get("name", "") for a in self.artists)

    @property
    def release_date(self) -> str:
        return self.manual_date or self.recording_date or self.album_date

    @property
    def provisional_date(self) -> bool:
        return bool(self.album_date and not (self.manual_date or self.recording_date))


class Origin(Base):
    __tablename__ = "origins"
    __table_args__ = (UniqueConstraint("track_uri", "source_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    track_uri: Mapped[str] = mapped_column(ForeignKey("tracks.uri", ondelete="CASCADE"))
    source_id: Mapped[str] = mapped_column()
    source_name: Mapped[str] = mapped_column()


class CatalogDecision(Base):
    """Decisão automática fixada; evidências novas não a substituem implicitamente."""

    __tablename__ = "catalog_decisions"
    track_uri: Mapped[str] = mapped_column(
        ForeignKey("tracks.uri", ondelete="CASCADE"), primary_key=True
    )
    identity: Mapped[str] = mapped_column(String(64))
    input_hash: Mapped[str] = mapped_column(String(64))
    engine_version: Mapped[str] = mapped_column(String(40))
    taxonomy_revision: Mapped[int] = mapped_column(Integer)
    manual_language: Mapped[str] = mapped_column(default="")
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=utcnow)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("track_uri", "provider"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    track_uri: Mapped[str] = mapped_column(ForeignKey("tracks.uri", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column()
    url: Mapped[str] = mapped_column(default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    fetched_at: Mapped[str] = mapped_column(default=utcnow)
    error: Mapped[str] = mapped_column(Text, default="")


class LanguageDecision(Base):
    """Decisão de idioma independente da catalogação de gêneros."""

    __tablename__ = "language_decisions"
    track_uri: Mapped[str] = mapped_column(
        ForeignKey("tracks.uri", ondelete="CASCADE"), primary_key=True
    )
    identity: Mapped[str] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(default="und")
    state: Mapped[str] = mapped_column(default="pending")
    origin: Mapped[str] = mapped_column(Text, default="")
    candidates: Mapped[list] = mapped_column(JSON, default=list)
    input_hash: Mapped[str] = mapped_column(String(64), default="")
    rules_version: Mapped[str] = mapped_column(default="")
    completed_version: Mapped[str] = mapped_column(default="")
    updated_at: Mapped[str] = mapped_column(default=utcnow)


class Playlist(Base):
    __tablename__ = "playlists"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    rules: Mapped[dict] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(default=True)
    spotify_id: Mapped[str | None] = mapped_column(nullable=True, unique=True)
    state: Mapped[str] = mapped_column(default="pending")
    synced_at: Mapped[str | None] = mapped_column(nullable=True)
    synced_revision: Mapped[int] = mapped_column(default=0)


class Preview(Base):
    __tablename__ = "previews"
    id: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column()
    revision: Mapped[int] = mapped_column()
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=utcnow)
    state: Mapped[str] = mapped_column(default="ready")


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column()
    state: Mapped[str] = mapped_column(default="running")
    stage: Mapped[str] = mapped_column(default="Preparando")
    processed: Mapped[int] = mapped_column(default=0)
    total: Mapped[int] = mapped_column(default=0)
    failures: Mapped[int] = mapped_column(default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[str] = mapped_column(default=utcnow)
    updated_at: Mapped[str] = mapped_column(default=utcnow)


class Proposal(Base):
    __tablename__ = "proposals"
    id: Mapped[int] = mapped_column(primary_key=True)
    alias: Mapped[str] = mapped_column()
    genre_id: Mapped[str] = mapped_column(ForeignKey("genres.id"))
    examples: Mapped[list] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(default="pending")


class SourceAttempt(Base):
    __tablename__ = "source_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    track_uri: Mapped[str] = mapped_column(
        ForeignKey("tracks.uri", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str] = mapped_column(index=True)
    outcome: Mapped[str] = mapped_column(index=True)
    http_status: Mapped[int | None] = mapped_column(nullable=True)
    service_code: Mapped[str | None] = mapped_column(nullable=True)
    duration_ms: Mapped[int] = mapped_column(default=0)
    request_count: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[str] = mapped_column(default=utcnow)
    finished_at: Mapped[str] = mapped_column(default=utcnow)
    message: Mapped[str] = mapped_column(Text, default="")


class CalibrationSample(Base):
    __tablename__ = "calibration_samples"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[str] = mapped_column(default=utcnow)
    state: Mapped[str] = mapped_column(default="draft")
    labels_revision: Mapped[int] = mapped_column(default=1)


class CalibrationItem(Base):
    __tablename__ = "calibration_items"
    __table_args__ = (UniqueConstraint("sample_id", "track_uri"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    sample_id: Mapped[int] = mapped_column(
        ForeignKey("calibration_samples.id", ondelete="CASCADE"), index=True
    )
    track_uri: Mapped[str] = mapped_column(ForeignKey("tracks.uri", ondelete="CASCADE"))
    partition: Mapped[str] = mapped_column()
    genre_id: Mapped[str | None] = mapped_column(ForeignKey("genres.id"), nullable=True)
    language: Mapped[str | None] = mapped_column(nullable=True)
    reviewed_at: Mapped[str | None] = mapped_column(nullable=True)


class RuleTrial(Base):
    __tablename__ = "rule_trials"
    id: Mapped[int] = mapped_column(primary_key=True)
    sample_id: Mapped[int] = mapped_column(
        ForeignKey("calibration_samples.id", ondelete="CASCADE"), index=True
    )
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("proposals.id", ondelete="CASCADE"), index=True
    )
    catalog_revision: Mapped[int] = mapped_column()
    labels_revision: Mapped[int] = mapped_column()
    created_at: Mapped[str] = mapped_column(default=utcnow)
    baseline: Mapped[dict] = mapped_column(JSON)
    candidate: Mapped[dict] = mapped_column(JSON)
    details: Mapped[list] = mapped_column(JSON, default=list)
    eligible: Mapped[bool] = mapped_column(default=False)
