from __future__ import annotations

from corretor.domain.enums import WorkflowStatus
from corretor.domain.errors import NotFoundError

from ..dto import BulkStatusResult, PendencyDetail, PendencyUpdate, PendencyView
from ..ports import Store


class PendencyService:
    def __init__(self, store: Store, clock) -> None:
        self.store = store
        self.clock = clock

    def update(
        self,
        pendency_id: int,
        update: PendencyUpdate,
        note: str = "",
        actor: str = "",
    ) -> PendencyDetail:
        detail = self.store.update_pendency(
            pendency_id=pendency_id,
            update=update,
            note=note,
            now=self.clock.now(),
            today=self.clock.today(),
            actor=actor,
        )
        if detail is None:
            raise NotFoundError("pendência não encontrada")
        return detail

    def update_status(
        self,
        pendency_id: int,
        status: WorkflowStatus,
        note: str = "",
        actor: str = "",
    ) -> PendencyView:
        view = self.store.update_status(
            pendency_id=pendency_id,
            status=status,
            now=self.clock.now(),
            today=self.clock.today(),
            note=note,
            actor=actor,
        )
        if view is None:
            raise NotFoundError("pendência não encontrada")
        return view

    def update_status_bulk(
        self,
        pendency_ids: list[int],
        status: WorkflowStatus,
        note: str = "",
        actor: str = "",
    ) -> BulkStatusResult:
        updated = unchanged = missing = 0
        seen: set[int] = set()
        today = self.clock.today()
        now = self.clock.now()
        for pendency_id in pendency_ids:
            if pendency_id in seen:
                continue
            seen.add(pendency_id)
            detail = self.store.get_pendency_detail(pendency_id, today)
            if detail is None:
                missing += 1
                continue
            if detail.view.workflow_status is status:
                unchanged += 1
                continue
            self.store.update_status(
                pendency_id=pendency_id,
                status=status,
                now=now,
                today=today,
                note=note,
                actor=actor,
            )
            updated += 1
        return BulkStatusResult(updated=updated, unchanged=unchanged, missing=missing)

    def mark_overdue(self, actor: str = "sistema") -> int:
        return self.store.mark_overdue(self.clock.today(), self.clock.now(), actor=actor)
