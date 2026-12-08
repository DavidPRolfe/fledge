"""The public API used by the web view and the CLI. Unauthenticated in the MVP."""

from collections.abc import Mapping
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from fledge.control.store import Store
from fledge.control.web.schemas import (
    EventOut,
    RunDetail,
    RunOut,
    existing_run,
    run_detail,
)


def public_routes(store: Store, load_errors: Mapping[str, str]) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/workflow-errors")
    async def workflow_errors() -> dict[str, str]:
        """Workflows that failed to load, with the reason."""
        return dict(load_errors)

    @router.get("/runs")
    async def list_runs() -> list[RunOut]:
        return [RunOut.model_validate(run) for run in await store.list_runs()]

    @router.get("/runs/{run_id}")
    async def get_run(run_id: UUID) -> RunDetail:
        return await run_detail(store, run_id)

    @router.get("/runs/{run_id}/events")
    async def list_events(
        run_id: UUID, after: Annotated[int, Query(ge=0)] = 0
    ) -> list[EventOut]:
        await existing_run(store, run_id)
        events = await store.list_events(run_id, after=after)
        return [EventOut.model_validate(event) for event in events]

    @router.post("/runs/{run_id}/cancel")
    async def cancel(run_id: UUID) -> RunOut:
        """Request cancel. 409 if the run has already finished."""
        await existing_run(store, run_id)
        if not await store.request_cancel(run_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "run has already finished")
        return RunOut.model_validate(await existing_run(store, run_id))

    return router
