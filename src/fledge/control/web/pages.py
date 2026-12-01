"""The server-rendered web view.

Forms post here rather than to the JSON API so that htmx gets HTML back: a
message to show on failure, or a redirect or refresh on success.
"""

from collections.abc import Mapping, Sequence
from typing import Annotated, Literal, get_args
from urllib.parse import parse_qsl
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ValidationError

from fledge.control.snapshots import TriggerBinding
from fledge.control.store import (
    RunPage,
    RunRow,
    RunSearch,
    RunStatus,
    Store,
    TerminalRunStatus,
)
from fledge.control.web import views
from fledge.control.web.public_api import launch_run
from fledge.control.web.schemas import (
    CallOut,
    EventOut,
    LaunchIn,
    RunOut,
    existing_run,
    run_detail,
)

_REFRESH = {"HX-Trigger": views.REFRESH_EVENT}
_FINISHED_PAGE = 25
_RUNS_PAGE = 50


async def _form[M: BaseModel](request: Request, model: type[M]) -> M:
    """Parse a urlencoded form; FastAPI's Form() would need python-multipart."""
    fields = dict(parse_qsl((await request.body()).decode()))
    try:
        return model.model_validate(fields)
    except ValidationError as err:
        message = "; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in err.errors()
        )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message) from err


def _message(err: HTTPException) -> HTMLResponse:
    return HTMLResponse(str(err.detail), status_code=err.status_code)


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


async def _items(store: Store, runs: Sequence[RunRow]) -> list[views.RunItem]:
    calls = await store.running_calls([run.id for run in runs])
    return [
        views.RunItem(
            RunOut.model_validate(run),
            CallOut.model_validate(calls[run.id]) if run.id in calls else None,
        )
        for run in runs
    ]


async def _run_list(store: Store, page: RunPage) -> views.RunList:
    return views.RunList(
        items=await _items(store, page.runs),
        total=page.total,
        newer=page.newer,
        older=page.older,
    )


def _list_routes(store: Store, workflows: Mapping[str, TriggerBinding]) -> APIRouter:
    """The pages that list runs: the workflows, one workflow, and all runs."""
    router = APIRouter(default_response_class=HTMLResponse)
    workflow_names = sorted(workflows)

    @router.get("/")
    async def index() -> str:
        active = await _items(store, await store.list_active_runs())
        last_run = await store.last_run_times()
        return str(views.workflows_page(workflow_names, active, last_run))

    @router.get("/workflows/{name}")
    async def workflow(
        name: str,
        active: Literal["all", ""] = "",
        before: UUID | None = None,
        after: UUID | None = None,
    ) -> str:
        # A workflow removed from the code still has a page while it has runs.
        if name not in workflows and name not in await store.last_run_times():
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no workflow {name!r}")
        runs = [run for run in await store.list_active_runs() if run.workflow == name]
        search = RunSearch(workflow=name, statuses=get_args(TerminalRunStatus))
        page = await store.search_runs(
            search, before=before, after=after, limit=_FINISHED_PAGE
        )
        return str(
            views.workflow_page(
                name,
                workflow_names,
                await _items(store, runs),
                show_all=active == "all",
                finished=await _run_list(store, page),
            )
        )

    @router.get("/runs")
    async def runs(
        q: str = "",
        workflow: str = "",
        run_status: Annotated[RunStatus | Literal[""], Query(alias="status")] = "",
        before: UUID | None = None,
        after: UUID | None = None,
    ) -> str:
        search = RunSearch(
            workflow=workflow or None,
            statuses=(run_status,) if run_status else (),
            text=q.strip(),
        )
        page = await store.search_runs(
            search, before=before, after=after, limit=_RUNS_PAGE
        )
        query = {"q": q, "workflow": workflow, "status": run_status}
        return str(views.runs_page(workflow_names, query, await _run_list(store, page)))

    return router


def page_routes(store: Store, workflows: Mapping[str, TriggerBinding]) -> APIRouter:
    router = APIRouter(default_response_class=HTMLResponse)
    router.include_router(_list_routes(store, workflows))

    @router.post("/runs")
    async def launch(request: Request) -> Response:
        try:
            run = await launch_run(store, workflows, await _form(request, LaunchIn))
        except HTTPException as err:
            return _message(err)
        return Response(
            status_code=status.HTTP_201_CREATED,
            headers={"HX-Redirect": f"/runs/{run.id}"},
        )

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
