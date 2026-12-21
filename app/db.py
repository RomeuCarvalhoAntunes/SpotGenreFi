from contextlib import closing, contextmanager
from pathlib import Path
import json
import sqlite3
import threading
import uuid

from sqlalchemy import create_engine, event, select, update
from sqlalchemy.orm import sessionmaker

from app.models import (
    Base,
    Evidence,
    Genre,
    Job,
    Playlist,
    Preview,
    Setting,
    SourceAttempt,
    utcnow,
)
from app.taxonomy import PROFILES


class Database:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)
        self.path = directory / "catalog.sqlite3"
        self.engine = create_engine(
            f"sqlite:///{self.path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        event.listen(self.engine, "connect", self._configure)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.operation_lock = threading.RLock()
        self._prepare_schema()
        self.path.chmod(0o600)
        with self.session() as session:
            for profile in PROFILES:
                if session.get(Genre, profile.id) is None:
                    session.add(
                        Genre(
                            id=profile.id,
                            name=profile.name,
                            languages=profile.languages,
                            aliases=profile.aliases,
                            description=profile.description,
                            parents=[],
                            dominant=None,
                        )
                    )
            session.flush()
            for profile in PROFILES:
                genre = session.get(Genre, profile.id)
                # A instalação inicial preenche os vínculos; edições posteriores ficam preservadas.
                if not session.get(Setting, "schema_version"):
                    genre.parents = profile.parents
                    genre.dominant = profile.dominant
            if not session.get(Setting, "schema_version"):
                session.add(Setting(key="schema_version", value={"number": 4}))
            if not session.get(Setting, "revision"):
                session.add(Setting(key="revision", value={"number": 1, "taxonomy": 1}))
            for job in session.scalars(select(Job).where(Job.state == "running")):
                job.state = "interrupted"
                job.message = "Sessão interrompida. Retome pelo painel."
            for playlist in session.scalars(
                select(Playlist).where(Playlist.state == "syncing")
            ):
                playlist.state = "interrupted"

    def _prepare_schema(self, backup=True):
        previous = None
        if self.path.is_file() and self.path.stat().st_size:
            with closing(sqlite3.connect(self.path)) as source:
                try:
                    row = source.execute(
                        "SELECT value FROM settings WHERE key='schema_version'"
                    ).fetchone()
                except sqlite3.DatabaseError:
                    raise ValueError(
                        "Catálogo sem versão compatível. Preserve o arquivo e confira sua origem."
                    ) from None
                previous = json.loads(row[0]).get("number") if row else None
                if previous not in (1, 2, 3, 4):
                    raise ValueError("Versão de catálogo incompatível.")
        if previous in (1, 2, 3) and backup:
            self.backup()
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(connection)
            if previous == 1:
                # Não invente um código HTTP para falhas antigas que não o registraram.
                rows = connection.execute(
                    select(Evidence).where(Evidence.error != "")
                ).mappings()
                for row in rows:
                    connection.execute(
                        SourceAttempt.__table__.insert().values(
                            track_uri=row["track_uri"],
                            provider=row["provider"],
                            outcome="unknown",
                            started_at=row["fetched_at"],
                            finished_at=row["fetched_at"],
                            message="Falha anterior sem código registrado.",
                            duration_ms=0,
                            request_count=0,
                        )
                    )
            if previous in (1, 2, 3):
                # Preserve a procedência desconhecida de resultados antigos.
                connection.exec_driver_sql(
                    "INSERT INTO language_decisions "
                    "(track_uri, identity, language, state, origin, candidates, "
                    "input_hash, rules_version, completed_version, updated_at) "
                    "SELECT uri, '', language, "
                    "CASE WHEN manual_language != '' OR status = 'confirmed' THEN 'manual' "
                    "WHEN language IN ('und', 'mul') THEN 'pending' ELSE 'preserved' END, "
                    "CASE WHEN manual_language != '' OR status = 'confirmed' THEN 'Confirmado por você' "
                    "ELSE 'Resultado anterior preservado; consulte as evidências' END, "
                    "'[]', '', 'legacy', '', imported_at FROM tracks "
                    "WHERE uri NOT IN (SELECT track_uri FROM language_decisions)"
                )
                connection.execute(
                    update(Setting)
                    .where(Setting.key == "schema_version")
                    .values(value={"number": 4})
                )
        if previous in (1, 2, 3):
            from app.language_decisions import backfill_provenance

            with self.session() as session:
                backfill_provenance(session)

    @staticmethod
    def _configure(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=30000")

    @contextmanager
    def session(self):
        # Transações curtas são serializadas entre coleta e decisões do usuário.
        with self.operation_lock, self.sessions() as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    def backup(self) -> Path:
        backups = self.directory / "backups"
        backups.mkdir(exist_ok=True)
        destination = (
            backups
            / f"catalog-{utcnow().replace(':', '-')}-{uuid.uuid4().hex[:6]}.sqlite3"
        )
        with (
            closing(sqlite3.connect(self.path)) as source,
            closing(sqlite3.connect(destination)) as target,
        ):
            source.backup(target)
            target.execute("DELETE FROM settings WHERE key LIKE 'oauth:%'")
            target.commit()
        destination.chmod(0o600)
        for old in sorted(backups.glob("catalog-*.sqlite3"), reverse=True)[10:]:
            old.unlink()
        return destination

    def restore(self, name: str):
        if Path(name).name != name:
            raise ValueError("Nome de backup inválido.")
        source_path = self.directory / "backups" / name
        if not source_path.is_file():
            raise ValueError("Backup não encontrado.")
        with closing(sqlite3.connect(":memory:")) as snapshot:
            with closing(
                sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
            ) as source:
                if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Backup inválido.")
                tables = {
                    row[0]
                    for row in source.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if (
                    not {
                        "tracks",
                        "genres",
                        "settings",
                        "jobs",
                        "playlists",
                        "previews",
                    }
                    <= tables
                ):
                    raise ValueError("O arquivo não é um catálogo compatível.")
                version = source.execute(
                    "SELECT value FROM settings WHERE key='schema_version'"
                ).fetchone()
                if not version or json.loads(version[0]).get("number") not in (
                    1,
                    2,
                    3,
                    4,
                ):
                    raise ValueError("Versão de backup incompatível.")
                # A cópia de segurança anterior à restauração pode expirar o arquivo
                # escolhido. Preserve seu conteúdo antes de aplicar a retenção.
                source.backup(snapshot)
            with self.operation_lock:
                self.backup()
                self.engine.dispose()
                with closing(sqlite3.connect(self.path)) as target:
                    snapshot.backup(target)
                self._prepare_schema(backup=False)
                with self.session() as session:
                    for playlist in session.scalars(select(Playlist)):
                        playlist.state = "pending"
                        playlist.synced_revision = 0
                    for job in session.scalars(
                        select(Job).where(Job.state == "running")
                    ):
                        job.state = "interrupted"
                        job.message = (
                            "O catálogo foi restaurado. Retome a sessão pelo painel."
                        )
                    for preview in session.scalars(select(Preview)):
                        preview.state = "stale"
                    bump(session)


def revision(session) -> dict:
    return dict(session.get(Setting, "revision").value)


def bump(session, taxonomy: bool = False):
    current = revision(session)
    current["number"] += 1
    current["taxonomy"] += int(taxonomy)
    session.get(Setting, "revision").value = current
    for playlist in session.scalars(select(Playlist)):
        playlist.state = "pending"


def get_setting(session, key: str, default=None):
    item = session.get(Setting, key)
    return item.value if item else default


def set_setting(session, key: str, value: dict):
    item = session.get(Setting, key)
    if item:
        item.value = value
    else:
        session.add(Setting(key=key, value=value))
