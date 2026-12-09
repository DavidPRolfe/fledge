import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest

from fledge.control.store import RunRow, Store, WorkflowRef
from fledge.control.web.app import create_app
from fledge.core import WorkItem
from fledge.harnesses import Usage
from fledge.triggers import Source

pytestmark = pytest.mark.anyio

IMPLEMENT = WorkflowRef("implement_issue", "snapshot-under-test")
TRIAGE = WorkflowRef("triage_issues", "snapshot-under-test")
ISSUES = Source("test.issue", "Test issue")
NOW = datetime.now(UTC)


@pytest.fixture
async def store(database_url: str) -> AsyncIterator[Store]:
    async with Store(database_url) as store:
        await store.save_snapshot(IMPLEMENT.snapshot_hash, {"workflow.py": ""})
        yield store


@pytest.fixture
async def client(store: Store) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(store, {}, {}))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def make_run(
    store: Store, database_url: str, workflow: WorkflowRef, days_ago: int = 0
) -> RunRow:
    """A run of the workflow that was created that many days ago."""
    work = WorkItem(
        external_id=f"{workflow.name}-{len(await store.list_runs())}",
        title="Fix the thing",
        body="Body",
        url=None,
        repo_url="https://example.test/repo.git",
        ref=None,
    )
    run = await store.create_run(workflow, ISSUES, work)
    assert run is not None
    # The store stamps runs with the database's clock, so a run from another
    # day has to be backdated behind its back.
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        await conn.execute(
            "UPDATE runs SET created_at = %s WHERE id = %s",
            (NOW - timedelta(days=days_ago), run.id),
        )
    backdated = await store.get_run(run.id)
    assert backdated is not None
    return backdated


async def spend(
    store: Store, database_url: str, run: RunRow, cost: str | None, days_ago: int = 0
) -> None:
    """Record a turn of the run that cost this much that many days ago."""
    position = len(await store.list_journal(run.id))
    call = await store.create_call(
        run.id, position, "step", "dev", function="m:dev", args={}
    )
    usage = Usage(
        model="claude-test",
        input_tokens=10,
        cached_input_tokens=0,
        output_tokens=5,
        cost_usd=None if cost is None else Decimal(cost),
    )
    await store.record_usage(run.id, call.id, "dev", usage)
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        await conn.execute(
            "UPDATE usage SET at = %s WHERE call_id = %s",
            (NOW - timedelta(days=days_ago), call.id),
        )


async def merge(store: Store, run: RunRow, after: timedelta) -> None:
    await store.record_merge(run.id, run.created_at + after)


def cells(html: str, row_start: str) -> list[str]:
    """The text of the table row that starts with this markup, cell by cell."""
    row = html[html.index(row_start) :].split("</tr>", maxsplit=1)[0]
    return [re.sub(r"<[^>]+>", "", cell) for cell in row.split("</td>")[:-1]]


def tile(html: str, label: str) -> tuple[str, str]:
    """The value and the note of the tile with this label."""
    after = html[html.index(f'<div class="label">{label}</div>') :]
    value, note = after.split("</div>")[1:3]
    return value.split(">")[-1], note.split(">")[-1]


def day(days_ago: int) -> str:
    value = NOW - timedelta(days=days_ago)
    return f"{value:%b} {value.day}"


async def test_metrics_page_totals_the_period_and_breaks_it_down_by_workflow(
    client: httpx.AsyncClient, store: Store, database_url: str
) -> None:
    quick = await make_run(store, database_url, IMPLEMENT, days_ago=2)
    await spend(store, database_url, quick, "4.00", days_ago=2)
    await spend(store, database_url, quick, "2.00", days_ago=1)
    await merge(store, quick, timedelta(hours=1))
    await store.finish_run(quick.id, "succeeded")
    slow = await make_run(store, database_url, IMPLEMENT, days_ago=1)
    await spend(store, database_url, slow, "3.00", days_ago=1)
    await merge(store, slow, timedelta(hours=3))
    unmerged = await make_run(store, database_url, IMPLEMENT)
    await spend(store, database_url, unmerged, None)
    triage = await make_run(store, database_url, TRIAGE)
    await spend(store, database_url, triage, "0.50")
    old = await make_run(store, database_url, IMPLEMENT, days_ago=40)
    await spend(store, database_url, old, "100.00", days_ago=40)
    await merge(store, old, timedelta(minutes=1))

    html = (await client.get("/metrics")).text

    assert '<a href="/metrics" aria-current="page">Metrics</a>' in html
    assert '<a href="/metrics?days=30" aria-current="true">30 days</a>' in html
    assert '<a href="/metrics?days=7">7 days</a>' in html
    assert '<a href="/metrics?days=90">90 days</a>' in html
    assert tile(html, "Spend") == ("$9.50", "$0.32 a day")
    assert tile(html, "Runs") == ("4", "1 finished")
    assert tile(html, "Avg cost per run") == ("$3.17", "all workflows")
    assert tile(html, "Pull requests merged") == ("2", "by 1 workflow")
    implement = '<tr><td class="mono"><a href="/workflows/implement_issue">'
    assert cells(html, implement) == [
        "implement_issue",
        "3",
        "$9.00",
        "$4.50",
        "2",
        "67%",
        "2h 00m",
        "$4.50",
    ]
    triage_row = '<tr><td class="mono"><a href="/workflows/triage_issues">'
    assert cells(html, triage_row)[1:] == ["1", "$0.50", "$0.50", *["\N{EM DASH}"] * 4]

    wider = (await client.get("/metrics", params={"days": 90})).text
    assert tile(wider, "Spend") == ("$109.50", "$1.22 a day")
    assert cells(wider, implement)[4:] == ["3", "75%", "1h 00m", "$36.33"]


async def test_metrics_page_charts_spend_per_day_by_workflow(
    client: httpx.AsyncClient, store: Store, database_url: str
) -> None:
    # Created before the period, so only its turns inside the period count,
    # and only in the chart: the tiles and the table leave the run out.
    implement = await make_run(store, database_url, IMPLEMENT, days_ago=10)
    await spend(store, database_url, implement, "50.00", days_ago=10)
    await spend(store, database_url, implement, "6.00", days_ago=2)
    await spend(store, database_url, implement, "1.50", days_ago=2)
    triage = await make_run(store, database_url, TRIAGE, days_ago=2)
    await spend(store, database_url, triage, "2.50", days_ago=2)
    await spend(store, database_url, triage, "1.00")
    await spend(store, database_url, triage, None)

    html = (await client.get("/metrics", params={"days": 7})).text

    assert html.count('<div class="metrics-bar">') == 7
    legend = html[html.index('<ul class="metrics-legend">') :].split("</ul>")[0]
    assert '<span class="metrics-swatch metrics-s0"></span>implement_issue' in legend
    assert '<span class="metrics-swatch metrics-s1"></span>triage_issues' in legend
    # $10 on the busiest day, so the axis tops out at $10.
    assert "<span>$10</span><span>$5</span><span>$0</span>" in html
    assert (
        '<div class="metrics-seg metrics-s0" style="height: 75.00%" '
        f'title="implement_issue, {day(2)}: $7.50"></div>'
        '<div class="metrics-seg metrics-s1" style="height: 25.00%" '
        f'title="triage_issues, {day(2)}: $2.50"></div>'
    ) in html
    assert f'title="triage_issues, {day(0)}: $1.00"' in html
    assert html.count('class="metrics-seg') == 3
    assert f"<span>{day(6)}</span><span>{day(0)}</span>" in html
    assert (
        'role="img" aria-label="Stacked bars of spend per day by workflow for the '
        f'last 7 days: $11.00 in all, the most on {day(2)} ($10.00)."'
    ) in html
    assert cells(html, f'<tr><th scope="row">{day(2)}</th>') == [
        f"{day(2)}$7.50",
        "$2.50",
        "$10.00",
    ]
    assert tile(html, "Spend") == ("$3.50", "$0.50 a day")


async def test_metrics_page_folds_the_smallest_spenders_into_one_series(
    client: httpx.AsyncClient, store: Store, database_url: str
) -> None:
    for n in range(8):
        workflow = WorkflowRef(f"workflow_{n}", IMPLEMENT.snapshot_hash)
        run = await make_run(store, database_url, workflow)
        await spend(store, database_url, run, f"{n + 1}.00")

    html = (await client.get("/metrics")).text

    legend = html[html.index('<ul class="metrics-legend">') :].split("</ul>")[0]
    assert legend.count("<li>") == 6
    assert "workflow_3" in legend
    assert "workflow_2" not in legend
    assert '<span class="metrics-swatch metrics-s5"></span>other workflows' in legend
    assert f'title="other workflows, {day(0)}: $6.00"' in html


async def test_metrics_page_for_an_empty_period_shows_dashes(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/metrics")

    assert response.status_code == 200
    html = response.text
    assert tile(html, "Spend") == ("\N{EM DASH}", "no cost reported")
    assert tile(html, "Runs") == ("0", "0 finished")
    assert tile(html, "Avg cost per run")[0] == "\N{EM DASH}"
    assert tile(html, "Pull requests merged")[0] == "\N{EM DASH}"
    assert "No runs in this period." in html
    assert "No spend recorded in this period." in html
    assert "$0.00" not in html
    assert "0%" not in html


@pytest.mark.parametrize("days", ["14", "0", "month"])
async def test_metrics_page_rejects_other_periods(
    client: httpx.AsyncClient, days: str
) -> None:
    response = await client.get("/metrics", params={"days": days})
    assert response.status_code == 422
