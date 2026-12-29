"""Próxima ação sugerida a partir dos dados reais, sem agendar consultas."""

from sqlalchemy import func, select

from app.catalog import catalog_query
from app.db import get_setting
from app.language_tasks import language_task
from app.models import CalibrationItem, Track
from app.analysis import selected_tracks


def analysis_flow(session, stats):
    selection = get_setting(session, "analysis_wizard_selection")
    selected = selected_tracks(select(Track.uri), selection)
    catalog = (
        Track.local.is_(False),
        ~Track.uri.startswith("spotify:local:"),
        Track.uri.in_(selected),
    )
    languages = dict(
        session.execute(
            select(Track.language, func.count())
            .where(*catalog)
            .group_by(Track.language)
        ).all()
    )
    total = sum(languages.values())
    pending = languages.get("und", 0) + languages.get("mul", 0)
    review = session.scalar(
        select(func.count()).select_from(
            catalog_query(session, status="review").where(*catalog).subquery()
        )
    )
    calibrated = (
        session.scalar(
            select(CalibrationItem.sample_id)
            .where(CalibrationItem.reviewed_at.is_not(None))
            .group_by(CalibrationItem.sample_id)
            .having(func.count() >= 50)
            .limit(1)
        )
        is not None
    )
    classified = bool(get_setting(session, "cataloguing_last_run", {}))
    job, execution = stats.get("job"), stats.get("execution", {})
    analysis_job = bool(job and job.kind in {"import", "classify", "diagnose"})
    task = language_task(execution)
    quota = bool(
        job
        and job.state in {"stopped", "interrupted"}
        and any(
            p.get("outcome") == "rate_limit"
            for p in execution.get("providers", {}).values()
        )
    )
    summary = {
        "total": total,
        "identified": total - pending,
        "language_pending": pending,
        "review_pending": review,
        "coverage": round((total - pending) / total * 100, 1) if total else 0,
    }

    def step(title, description, href, label):
        return {
            "title": title,
            "description": description,
            "href": href,
            "label": label,
        }

    if not stats.get("connected"):
        next_step = step(
            "Conecte sua biblioteca",
            "Autorize sua conta Spotify para escolher quais músicas organizar.",
            "/auth/start",
            "Conectar Spotify",
        )
    elif not total:
        next_step = step(
            "Escolha as músicas para começar",
            "Sincronize algumas playlists, suas curtidas ou toda a biblioteca.",
            "/library",
            "Escolher músicas",
        )
    elif stats.get("busy") and job and not analysis_job:
        next_step = step(
            "Organização de playlists em andamento",
            "Aguarde essa operação terminar antes de iniciar outra coleta de músicas.",
            "/cleanup" if job.kind == "cleanup" else "/playlists",
            "Acompanhar playlists",
        )
    elif stats.get("busy"):
        next_step = step(
            "Pesquisa de idiomas em andamento" if task else "Coleta em andamento",
            "As consultas concluídas ficam salvas. Você pode acompanhar a faixa atual ou parar a sessão.",
            "#session-panel",
            "Acompanhar sessão",
        )
    elif pending:
        next_step = step(
            "Revise os idiomas que faltam",
            f"{pending} músicas ainda precisam de um idioma. Confira as fontes ou pesquise apenas essas pendências antes de calibrar.",
            "/languages",
            "Revisar idiomas",
        )
    elif not review:
        next_step = step(
            "Prepare suas playlists",
            "As músicas do catálogo estão classificadas. Monte as regras e confira a seleção antes de enviar ao Spotify.",
            "/playlists",
            "Montar playlists",
        )
    elif not calibrated:
        next_step = step(
            "Ajuste os critérios à sua percepção",
            "Com os idiomas definidos, use uma amostra para ensinar como você separa os gêneros.",
            "/calibration",
            "Calibrar critérios",
        )
    elif not classified:
        next_step = step(
            "Classifique as músicas com os dados salvos",
            "Aplique os critérios calibrados. Os casos sem evidência suficiente seguem para revisão manual.",
            "/analysis/classification",
            "Classificar músicas",
        )
    else:
        next_step = step(
            "Confira as classificações pendentes",
            f"{review} músicas precisam de uma decisão sua. Abra as evidências e confirme a classificação quando tiver certeza.",
            "/analysis/review",
            "Revisar classificações",
        )
    return {
        "summary": summary,
        "next": next_step,
        "session": {
            "visible": analysis_job,
            "quota_paused": quota,
            "language_task": bool(task),
            "can_resume": bool(
                job
                and not stats.get("busy")
                and job.kind in {"import", "classify"}
                and job.state in {"stopped", "interrupted"}
                and not quota
            ),
        },
    }
