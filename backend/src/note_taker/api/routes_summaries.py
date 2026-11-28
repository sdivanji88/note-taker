"""HTTP routes for the summarize wizard."""

from dataclasses import asdict

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from note_taker.api.deps import Svc
from note_taker.models import SelectableNote, SummarizableBook, SummaryDraft
from note_taker.summary_common import SummaryDraftNotFound

router = APIRouter()


class GenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note_ids: list[str]


class DraftUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str


class PushIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replace: bool = False
    push_sources: bool = False


@router.get("/summaries/status")
def summary_status(svc: Svc) -> dict:
    return svc.summaries.status()


@router.get("/summaries/books")
def list_summarizable_books(svc: Svc) -> list[SummarizableBook]:
    svc.summaries.require_enabled()
    return svc.summaries.list_books()


@router.get("/summaries/books/{slug}/notes")
def list_notes(slug: str, svc: Svc) -> list[SelectableNote]:
    svc.summaries.require_enabled()
    return svc.summaries.list_notes(slug)


@router.get("/summaries/books/{slug}/draft")
def get_draft(slug: str, svc: Svc) -> SummaryDraft:
    svc.summaries.require_enabled()
    draft = svc.summaries.get_draft(slug)
    if draft is None:
        raise SummaryDraftNotFound(f"no summary draft for {slug}")
    return draft


@router.post("/summaries/books/{slug}/generate")
def generate(slug: str, body: GenerateIn, svc: Svc) -> SummaryDraft:
    return svc.summaries.generate(slug, body.note_ids)


@router.put("/summaries/books/{slug}/draft")
def update_draft(slug: str, body: DraftUpdateIn, svc: Svc) -> SummaryDraft:
    return svc.summaries.update_draft(slug, body.body)


@router.post("/summaries/books/{slug}/regenerate")
def regenerate(slug: str, svc: Svc) -> SummaryDraft:
    return svc.summaries.regenerate(slug)


@router.post("/summaries/books/{slug}/push")
def push_summary(slug: str, body: PushIn, svc: Svc) -> dict:
    result = svc.summaries.push(
        slug, replace=body.replace, push_sources=body.push_sources
    )
    return asdict(result)
