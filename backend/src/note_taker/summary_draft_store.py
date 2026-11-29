from note_taker.jsonio import read_json, write_json_atomic
from note_taker.models import SummaryDraft
from note_taker.paths import DataPaths


class SummaryDraftStore:
    """One JSON draft file per book slug under data/summaries/."""

    def __init__(self, paths: DataPaths):
        self._paths = paths

    def get(self, slug: str) -> SummaryDraft | None:
        path = self._paths.summary_draft_file(slug)
        if not path.exists():
            return None
        return SummaryDraft.model_validate(read_json(path))

    def put(self, draft: SummaryDraft) -> SummaryDraft:
        self._paths.summaries_dir.mkdir(parents=True, exist_ok=True)
        write_json_atomic(
            self._paths.summary_draft_file(draft.book_slug),
            draft.model_dump(mode="json"),
        )
        return draft

    def delete(self, slug: str) -> None:
        # missing_ok: delete means "ensure gone", not "must have existed".
        path = self._paths.summary_draft_file(slug)
        path.unlink(missing_ok=True)
