"""The server-rendered web view.

Buttons post here rather than to the JSON API so that htmx gets HTML back: a
message to show on failure, or a refresh on success.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import HTMLResponse

from fledge.control.store import Store
from fledge.control.web import views
from fledge.control.web.schemas import (
    EventOut,
    RunOut,
    existing_run,
    run_detail,
)

_REFRESH = {"HX-Trigger": views.REFRESH_EVENT}


async def _events(store: Store, run_id: UUID, after: int) -> list[EventOut]:
    return [
        EventOut.model_validate(event)
        for event in await store.list_events(run_id, after=after)
    ]


async def _live(
    store: Store, run_id: UUID, after: int, agent: str | None, shown: int
) -> Response:
    detail = await run_detail(store, run_id)
    if agent is None and views.agent_turns(detail.calls):
        # The page was rendered before any agent ran, so it has no thread to
        # update. Reloading opens it on the agent that is now running.
        return Response(headers={"HX-Refresh": "true"})
    events = await _events(store, run_id, after)
    return HTMLResponse(str(views.run_live(detail, events, after, agent, shown)))


def page_routes(store: Store) -> APIRouter:
    router = APIRouter(default_response_class=HTMLResponse)

    @router.get("/")
    async def index() -> str:
        runs = [RunOut.model_validate(run) for run in await store.list_runs()]
        return str(views.index_page(runs))

    @router.get("/runs/{run_id}")
    async def run_page(run_id: UUID, agent: str | None = None) -> str:
        detail = await run_detail(store, run_id)
        return str(views.run_page(detail, await _events(store, run_id, 0), agent))

    @router.get("/runs/{run_id}/live")
    async def run_live(
        run_id: UUID,
        after: Annotated[int, Query(ge=0)] = 0,
        agent: str | None = None,
        shown: Annotated[int, Query(ge=0)] = 0,
    ) -> Response:
        return await _live(store, run_id, after, agent, shown)

    @router.post("/runs/{run_id}/cancel")
    async def cancel(run_id: UUID) -> Response:
        await existing_run(store, run_id)
        if not await store.request_cancel(run_id):
            return HTMLResponse(
                "run has already finished",
                status_code=status.HTTP_409_CONFLICT,
                headers=_REFRESH,
            )
        return HTMLResponse("", headers=_REFRESH)

    return router
