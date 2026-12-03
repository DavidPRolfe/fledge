"""The figures on a workflow's page: what its recent runs cost and how they ended.

This module imports neither the store nor the views, so both can import it.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from htpy import Element, div, span

WINDOW = timedelta(days=30)
WINDOW_LABEL = f"Last {WINDOW.days} days"

_NONE = "\N{EM DASH}"


@dataclass(frozen=True)
class WorkflowMetrics:
    """Totals over one workflow's runs created within the window."""

    runs: int
    finished: int
    succeeded: int
    merged: int
    """Runs whose pull request merged."""
    costed: int
    """Runs that have a cost."""
    spend: Decimal | None
    """None when no run has a cost."""
    median_time_to_merge: timedelta | None
    p90_time_to_merge: timedelta | None
    median_duration: timedelta | None
    """From start to finish, over finished runs."""
    p90_duration: timedelta | None


def _money(amount: Decimal | None, per: int = 1) -> str:
    return _NONE if amount is None or per == 0 else f"${amount / per:.2f}"


def _rate(part: int, whole: int) -> str:
    return _NONE if whole == 0 else f"{part / whole:.0%}"


def _span(value: timedelta | None) -> str:
    if value is None:
        return _NONE
    minutes, seconds = divmod(int(value.total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _within(p90: timedelta | None) -> str:
    return "" if p90 is None else f"90% within {_span(p90)}"


def _count(count: int, noun: str = "run") -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _tile(label: str, value: str, note: str) -> Element:
    return div(".card")[
        span(".label")[label],
        div(".wf-tile-value")[value],
        div(".mono.muted")[note],
    ]


def tiles(metrics: WorkflowMetrics) -> Element:
    """Spend for every workflow, then merge figures for one that merges pull
    requests and run outcomes for one that does not."""
    shown = [
        _tile("Spend", _money(metrics.spend), _count(metrics.runs)),
        _tile(
            "Avg cost per run",
            _money(metrics.spend, metrics.costed),
            f"over {_count(metrics.costed)} with a cost",
        ),
    ]
    if metrics.merged:
        shown += [
            _tile(
                "Cost per merged PR",
                _money(metrics.spend, metrics.merged),
                f"spend / {metrics.merged} merged",
            ),
            _tile(
                "Merge rate",
                _rate(metrics.merged, metrics.runs),
                f"{metrics.merged} of {_count(metrics.runs)}",
            ),
            _tile(
                "Median time to merge",
                _span(metrics.median_time_to_merge),
                _within(metrics.p90_time_to_merge),
            ),
        ]
    else:
        shown += [
            _tile(
                "Success rate",
                _rate(metrics.succeeded, metrics.finished),
                f"{metrics.succeeded} of {_count(metrics.finished, 'finished run')}",
            ),
            _tile(
                "Median duration",
                _span(metrics.median_duration),
                _within(metrics.p90_duration),
            ),
        ]
    return div(".wf-tiles")[shown]
