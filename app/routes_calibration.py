"""Fluxo web de seleção, revisão e comparação de critérios."""

from fastapi import APIRouter, Request
from sqlalchemy import select

from app.models import CalibrationItem, CalibrationSample, Proposal, Track


def calibration_routes(calibration, render, redirect, local_edit):
    router, db = APIRouter(), calibration.db

    @router.get("/calibration")
    def home(request: Request):
        with db.session() as session:
            samples = list(
                session.scalars(
                    select(CalibrationSample)
                    .order_by(CalibrationSample.id.desc())
                    .limit(20)
                )
            )
        return render(request, "calibration.html", sample=None, samples=samples)

    @router.post("/calibration/create")
    @local_edit
    def create():
        sample_id = calibration.create()
        return redirect(
            f"/calibration/{sample_id}",
            "Amostra criada com gravações reais do catálogo. Confira a seleção antes de iniciar.",
        )

    @router.get("/calibration/{sample_id}")
    def show(request: Request, sample_id: int, page: int = 1):
        page = max(1, min(page, 5))
        with db.session() as session:
            sample = session.get(CalibrationSample, sample_id)
            if not sample:
                raise ValueError("Amostra não encontrada.")
            items = list(
                session.execute(
                    select(CalibrationItem, Track)
                    .join(Track, CalibrationItem.track_uri == Track.uri)
                    .where(CalibrationItem.sample_id == sample_id)
                    .order_by(CalibrationItem.id)
                )
            )
            reviewed = sum(bool(item.reviewed_at) for item, track in items)
            proposals = []
            for proposal in session.scalars(
                select(Proposal).where(Proposal.state == "pending")
            ):
                trial, valid = calibration.latest(session, proposal.id)
                proposals.append({"proposal": proposal, "trial": trial, "valid": valid})
        return render(
            request,
            "calibration.html",
            sample=sample,
            rows=items[(page - 1) * 10 : page * 10],
            reviewed=reviewed,
            page=page,
            proposals=proposals,
        )

    @router.post("/calibration/{sample_id}/start")
    @local_edit
    async def start(request: Request, sample_id: int):
        form = await request.form()
        if form.get("reviewed_selection") != "1":
            raise ValueError("Confira a composição da amostra antes de iniciar.")
        calibration.freeze(sample_id)
        return redirect(
            f"/calibration/{sample_id}",
            "Composição fixada: 30 referências e 20 faixas de validação. Registre sua classificação para cada gravação.",
        )

    @router.post("/calibration/{sample_id}/replace/{item_id}")
    @local_edit
    async def replace(request: Request, sample_id: int, item_id: int):
        form = await request.form()
        calibration.replace(sample_id, item_id, form.get("uri", ""))
        return redirect(
            f"/calibration/{sample_id}?page={form.get('page', '1')}",
            "Gravação substituída; a partição foi mantida.",
        )

    @router.post("/calibration/{sample_id}/label/{item_id}")
    @local_edit
    async def label(request: Request, sample_id: int, item_id: int):
        form = await request.form()
        calibration.label(
            sample_id, item_id, form.get("genre_id", ""), form.get("language", "")
        )
        return redirect(
            f"/calibration/{sample_id}?page={form.get('page', '1')}",
            "Referência salva na amostra. A classificação do catálogo foi preservada.",
        )

    @router.post("/calibration/{sample_id}/generate")
    @local_edit
    def generate(sample_id: int):
        count = calibration.generate(sample_id)
        return redirect(
            f"/calibration/{sample_id}",
            f"{count} novos critérios sustentados pelas 30 referências. Avalie cada um antes de aprovar.",
        )

    @router.post("/calibration/{sample_id}/evaluate/{proposal_id}")
    @local_edit
    def evaluate(sample_id: int, proposal_id: int):
        calibration.evaluate(sample_id, proposal_id)
        return redirect(
            f"/proposals/{proposal_id}",
            "Comparação calculada sobre as 20 faixas de validação, sem alterar o catálogo.",
        )

    return router
