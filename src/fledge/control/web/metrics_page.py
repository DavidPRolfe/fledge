"""The Metrics page: what runs cost and what they merged over a period."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, get_args

from htpy import (
    Element,
    Node,
    a,
    details,
    div,
    h1,
    h2,
    li,
    p,
    section,
    span,
    summary,
    table,
    tbody,
    td,
    th,
    thead,
    tr,
    ul,
)

from fledge.control.store import Store
from fledge.control.web.views import _cost, _duration, _page

# Query parameters arrive as text, and a literal is not coerced from it.
type Period = Literal["7", "30", "90"]

_NONE = "\N{EM DASH}"
# The stylesheet has this many series colours, metrics-s0 onwards. With more
# workflows than that, the smallest spenders share the last one.
_COLOURS = 6
_OTHER = "other workflows"


@dataclass(frozen=True)
class WorkflowMetrics:
    """One workflow's runs created in the period, counting each run's whole cost."""

    workflow: str
    runs: int
    finished: int
    spend: Decimal | None
    costed_runs: int
    """How many of the runs have a known cost."""
    merged: int
    median_time_to_merge: timedelta | None
    """From a run's creation to its merge. None when no run merged."""


@dataclass(frozen=True)
class DaySpend:
    """What one workflow's agent turns cost on one UTC day."""

    day: date
    workflow: str
    cost_usd: Decimal


@dataclass(frozen=True)
class Metrics:
    days: int
    today: date
    """The last day of the period, in UTC."""
    workflows: Sequence[WorkflowMetrics]
    spend: Sequence[DaySpend]

    @property
    def first_day(self) -> date:
        return self.today - timedelta(days=self.days - 1)


async def load(store: Store, period: Period) -> Metrics:
    days = int(period)
    today = datetime.now(UTC).date()
    since = datetime.combine(today - timedelta(days=days - 1), time.min, UTC)
    return Metrics(
        days=days,
        today=today,
        workflows=[
            WorkflowMetrics(*row) for row in await store.metrics_by_workflow(since)
        ],
        spend=[DaySpend(*row) for row in await store.daily_spend(since)],
    )


def _per(total: Decimal | None, count: int) -> Decimal | None:
    return None if total is None or not count else total / count


def _day(value: date) -> str:
    return f"{value:%b} {value.day}"


def _tile(label: str, value: str, note: str) -> Element:
    return div(".card.metrics-tile")[
        div(".label")[label],
        div(".metrics-value")[value],
        div(".mono.muted")[note],
    ]


def _tiles(metrics: Metrics) -> Element:
    rows = metrics.workflows
    costs = [row.spend for row in rows if row.spend is not None]
    spend = sum(costs, Decimal(0)) if costs else None
    merged = sum(row.merged for row in rows)
    merging = sum(row.merged > 0 for row in rows)
    return div(".metrics-tiles")[
        _tile(
            "Spend",
            _cost(spend),
            "no cost reported"
            if spend is None
            else f"{_cost(spend / metrics.days)} a day",
        ),
        _tile(
            "Runs",
            str(sum(row.runs for row in rows)),
            f"{sum(row.finished for row in rows)} finished",
        ),
        _tile(
            "Avg cost per run",
            _cost(_per(spend, sum(row.costed_runs for row in rows))),
            "all workflows",
        ),
        _tile(
            "Pull requests merged",
            str(merged) if merged else _NONE,
            f"by {merging} workflow{'' if merging == 1 else 's'}"
            if merging
            else "no workflow merged any",
        ),
    ]


def _merge_cells(row: WorkflowMetrics) -> list[str]:
    if row.median_time_to_merge is None:
        return [_NONE] * 4
    # _duration formats the time between two instants; any start will do.
    start = datetime.min.replace(tzinfo=UTC)
    return [
        str(row.merged),
        f"{row.merged / row.runs:.0%}",
        _duration(start, start + row.median_time_to_merge),
        _cost(_per(row.spend, row.merged)),
    ]


def _workflow_table(rows: Sequence[WorkflowMetrics]) -> Element:
    headings = [
        "Runs",
        "Spend",
        "Avg cost / run",
        "Merged",
        "Merge rate",
        "Median time to merge",
        "Cost / merged PR",
    ]
    return div(".card.flush")[
        table(".metrics-table")[
            thead[
                tr[
                    th(scope="col")["Workflow"],
                    (th(".num", scope="col")[heading] for heading in headings),
                ]
            ],
            tbody[
                [
                    tr[
                        td(".mono")[a(href=f"/workflows/{row.workflow}")[row.workflow]],
                        td(".mono.num")[str(row.runs)],
                        td(".mono.num")[_cost(row.spend)],
                        td(".mono.num")[_cost(_per(row.spend, row.costed_runs))],
                        (td(".mono.num")[cell] for cell in _merge_cells(row)),
                    ]
                    for row in rows
                ]
                or tr[td(".muted", colspan="8")["No runs in this period."]]
            ],
        ]
    ]


@dataclass(frozen=True)
class _Chart:
    series: Sequence[str]
    """The stacked series, bottom first: workflow names, then maybe _OTHER."""
    days: Sequence[date]
    spend: dict[date, dict[str, Decimal]]
    """Each day's spend by series, for the days that have any."""

    def total(self, day: date) -> Decimal:
        return sum(self.spend.get(day, {}).values(), Decimal(0))


def _chart_data(metrics: Metrics) -> _Chart:
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)
    for item in metrics.spend:
        totals[item.workflow] += item.cost_usd
    series = sorted(totals)
    if len(series) > _COLOURS:
        biggest = sorted(totals, key=lambda name: (-totals[name], name))
        series = [*sorted(biggest[: _COLOURS - 1]), _OTHER]
    spend: defaultdict[date, defaultdict[str, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    for item in metrics.spend:
        name = item.workflow if item.workflow in series else _OTHER
        spend[item.day][name] += item.cost_usd
    return _Chart(
        series=series,
        days=[metrics.first_day + timedelta(days=n) for n in range(metrics.days)],
        spend={day: dict(by_series) for day, by_series in spend.items()},
    )


def _axis_top(highest: Decimal) -> Decimal:
    """The smallest of $0.10, $0.20, $0.50, $1, $2, $5, ... that fits the bars."""
    scale = Decimal("0.1")
    while True:
        for multiple in (1, 2, 5):
            if multiple * scale >= highest:
                return multiple * scale
        scale *= 10


def _axis_label(value: Decimal, top: Decimal) -> str:
    return _cost(value) if top < 10 else f"${value:.0f}"


def _bars(chart: _Chart, top: Decimal) -> list[Element]:
    return [
        div(".metrics-bar")[
            [
                div(
                    f".metrics-seg.metrics-s{slot}",
                    style=f"height: {cost / top * 100:.2f}%",
                    title=f"{name}, {_day(day)}: {_cost(cost)}",
                )
                for slot, name in enumerate(chart.series)
                if (cost := chart.spend.get(day, {}).get(name))
            ]
        ]
        for day in chart.days
    ]


def _spend_table(chart: _Chart) -> Element:
    """The chart's figures, for readers who can't use the bars."""
    return details(".metrics-data")[
        summary["Spend per day as a table"],
        table(".metrics-table")[
            thead[
                tr[
                    th(scope="col")["Day"],
                    (th(".num", scope="col")[name] for name in chart.series),
                    th(".num", scope="col")["Total"],
                ]
            ],
            tbody[
                (
                    tr[
                        th(scope="row")[_day(day)],
                        [
                            td(".mono.num")[_cost(chart.spend[day].get(name))]
                            for name in chart.series
                        ],
                        td(".mono.num")[_cost(chart.total(day))],
                    ]
                    for day in chart.days
                    if day in chart.spend
                )
            ],
        ],
    ]


def _spend_chart(metrics: Metrics) -> Node:
    chart = _chart_data(metrics)
    if not chart.series:
        return p(".muted")["No spend recorded in this period."]
    peak = max(chart.days, key=chart.total)
    top = _axis_top(chart.total(peak))
    total = sum((chart.total(day) for day in chart.days), Decimal(0))
    description = (
        f"Stacked bars of spend per day by workflow for the last {metrics.days} "
        f"days: {_cost(total)} in all, the most on {_day(peak)} "
        f"({_cost(chart.total(peak))})."
    )
    return [
        div(".section-head")[
            h2["Spend per day"],
            ul(".metrics-legend")[
                (
                    li[span(f".metrics-swatch.metrics-s{slot}"), name]
                    for slot, name in enumerate(chart.series)
                )
            ],
        ],
        div(".metrics-plot")[
            div(".metrics-axis", aria_hidden="true")[
                span[_axis_label(top, top)],
                span[_axis_label(top / 2, top)],
                span["$0"],
            ],
            div(".metrics-plot-area")[
                div(".metrics-bars", role="img", aria_label=description)[
                    _bars(chart, top)
                ],
                div(".metrics-dates", aria_hidden="true")[
                    span[_day(chart.days[0])], span[_day(chart.days[-1])]
                ],
            ],
        ],
        _spend_table(chart),
    ]


def metrics_page(metrics: Metrics) -> Element:
    return _page(
        "Metrics · fledge",
        [
            div(".section-head")[
                h1["Metrics"],
                div(".metrics-periods", role="group", aria_label="Period")[
                    (
                        a(
                            href=f"/metrics?days={period}",
                            aria_current="true"
                            if int(period) == metrics.days
                            else None,
                        )[f"{period} days"]
                        for period in get_args(Period.__value__)
                    )
                ],
            ],
            _tiles(metrics),
            section(".card.metrics-chart")[_spend_chart(metrics)],
            h2["By workflow"],
            _workflow_table(metrics.workflows),
            p(".muted.metrics-note")[
                "Merge columns are blank for a workflow with no merged pull "
                "request in the period."
            ],
        ],
        section="metrics",
    )
