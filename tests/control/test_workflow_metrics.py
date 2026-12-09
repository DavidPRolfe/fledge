from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest

from fledge.control.store import RunRow, Store, TerminalRunStatus, WorkflowRef
from fledge.control.web.app import create_app
from fledge.core import WorkItem
from fledge.harnesses import Usage
from fledge.triggers import Source

pytestmark = pytest.mark.anyio

WORKFLOW = WorkflowRef("ticket_to_pr", "snapshot-under-test")
PAGE = "/workflows/ticket_to_pr"
DASH = "\N{EM DASH}"
MERGE_LABELS = ["Cost per merged PR", "Merge rate", "Median time to merge"]


@pytest.fixture
async def store(database_url: str) -> AsyncIterator[Store]:
    async with Store(database_url) as store:
        await store.save_snapshot(WORKFLOW.snapshot_hash, {"ticket_to_pr.py": ""})
        yield store


@pytest.fixture
async def client(store: Store) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(store, {}, {}))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def make_run(store: Store, external_id: str, cost: str | None = None) -> RunRow:
    work = WorkItem(
        external_id=external_id,
        title=f"Run {external_id}",
        body="Body",
        url=None,
        repo_url="https://example.test/repo.git",
        ref=None,
    )
    run = await store.create_run(WORKFLOW, Source("test.issue", "Test issue"), work)
    assert run is not None
    if cost is not None:
        call = await store.create_call(
            run.id, 0, kind="step", name="dev", function="fledge.steps:dev", args={}
        )
        usage = Usage(
            model=None,
            input_tokens=10,
            cached_input_tokens=0,
            output_tokens=5,
            cost_usd=Decimal(cost),
        )
        await store.record_usage(run.id, call.id, "dev", usage)
    return run


def tile(label: str, value: str, note: str) -> str:
    return (
        f'<div class="card"><span class="label">{label}</span>'
        f'<div class="wf-tile-value">{value}</div>'
        f'<div class="mono muted">{note}</div></div>'
    )


async def test_workflow_page_shows_spend_and_cost_and_duration_columns(
    client: httpx.AsyncClient, store: Store
) -> None:
    costly = await make_run(store, "1", cost="3.00")
    await make_run(store, "2", cost="1.00")
    await make_run(store, "3")
    await store.mark_run_running(costly.id)
    await store.finish_run(costly.id, "succeeded")

    html = (await client.get(PAGE)).text

    assert "Last 30 days" in html
    assert tile("Spend", "$4.00", "3 runs") in html
    assert tile("Avg cost per run", "$2.00", "over 2 runs with a cost") in html
    finished_head = (
        "<th>Status</th><th>Run</th><th>Cost</th><th>Finished</th><th>Duration</th>"
    )
    assert finished_head in html
    assert '<td class="mono">$3.00</td>' in html
    assert '<td class="mono">$1.00</td>' in html
    assert f'<td class="mono">{DASH}</td>' in html


async def test_workflow_with_merged_runs_shows_merge_figures(
    client: httpx.AsyncClient, store: Store
) -> None:
    for external_id, hours in [("1", 1), ("2", 2), ("3", 10)]:
        run = await make_run(store, external_id, cost="2.00")
        await store.record_merge(run.id, run.created_at + timedelta(hours=hours))
        await store.finish_run(run.id, "succeeded")
    unmerged = await make_run(store, "4", cost="2.00")
    await store.finish_run(unmerged.id, "failed")

    html = (await client.get(PAGE)).text

    assert tile("Spend", "$8.00", "4 runs") in html
    assert tile("Cost per merged PR", "$2.67", "spend / 3 merged") in html
    assert tile("Merge rate", "75%", "3 of 4 runs") in html
    assert tile("Median time to merge", "2h 00m", "90% within 8h 24m") in html
    assert "Success rate" not in html
    assert "Median duration" not in html
    assert "<th>Cost</th><th>Time to merge</th><th>Finished</th>" in html
    assert '<td class="mono">$2.00</td><td class="mono">10h 00m</td>' in html
    assert f'<td class="mono">$2.00</td><td class="mono">{DASH}</td>' in html


async def test_workflow_without_merged_runs_shows_outcomes_instead(
    client: httpx.AsyncClient, store: Store, database_url: str
) -> None:
    runs = [await make_run(store, str(index)) for index in range(4)]
    outcomes: list[TerminalRunStatus] = ["succeeded", "succeeded", "failed"]
    for run, status in zip(runs, outcomes, strict=False):
        await store.mark_run_running(run.id)
        await store.finish_run(run.id, status)
    # The store stamps both ends of a run with the database clock, so the
    # durations to take a median of are written directly.
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        for run, minutes in zip(runs, [1, 2, 9], strict=False):
            await conn.execute(
                "UPDATE runs SET finished_at = started_at + %s WHERE id = %s",
                (timedelta(minutes=minutes), run.id),
            )

    html = (await client.get(PAGE)).text

    assert tile("Success rate", "67%", "2 of 3 finished runs") in html
    assert tile("Median duration", "2m 00s", "90% within 7m 36s") in html
    for label in [*MERGE_LABELS, "Time to merge"]:
        assert label not in html


async def test_figures_with_nothing_to_compute_from_show_a_dash(
    client: httpx.AsyncClient, store: Store, database_url: str
) -> None:
    old = await make_run(store, "1", cost="5.00")
    await store.record_merge(old.id, old.created_at + timedelta(hours=1))
    await store.finish_run(old.id, "succeeded")
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        await conn.execute(
            "UPDATE runs SET created_at = created_at - %s WHERE id = %s",
            (timedelta(days=31), old.id),
        )
    await make_run(store, "2")

    html = (await client.get(PAGE)).text

    assert tile("Spend", DASH, "1 run") in html
    assert tile("Avg cost per run", DASH, "over 0 runs with a cost") in html
    assert tile("Success rate", DASH, "0 of 0 finished runs") in html
    assert tile("Median duration", DASH, "") in html
    for label in MERGE_LABELS:
        assert label not in html
    assert "$0.00" not in html
    assert "0%" not in html
