"""The run page's breakdown: what each agent and call cost, and where the time went."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from htpy import (
    Element,
    Node,
    div,
    fragment,
    h2,
    li,
    p,
    section,
    span,
    strong,
    table,
    tbody,
    td,
    th,
    thead,
    tr,
    ul,
)

from fledge.control.store import UsageRow
from fledge.control.web.schemas import CallOut

STEPS = "steps"

# How many segment patterns the stylesheet defines (.seg-0 onwards).
_PATTERNS = 6


@dataclass(frozen=True)
class RunMetrics:
    """What the breakdown is drawn from besides the run's journal."""

    usage: Sequence[UsageRow]
    now: datetime
    """A call that is still running is counted up to here."""


@dataclass(frozen=True)
class AgentCost:
    agent: str
    models: tuple[str, ...]
    turns: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal | None
    """None when none of the agent's turns reported a cost."""


@dataclass(frozen=True)
class TimeGroup:
    name: str
    """`STEPS` for the run's steps together, else the name of a wait."""
    elapsed: timedelta


def _total(costs: Iterable[Decimal | None]) -> Decimal | None:
    known = [cost for cost in costs if cost is not None]
    return sum(known, Decimal(0)) if known else None


def call_costs(usage: Sequence[UsageRow]) -> dict[UUID, Decimal | None]:
    """What each call with usage cost. None when its usage has tokens only."""
    by_call: dict[UUID, list[Decimal | None]] = {}
    for row in usage:
        by_call.setdefault(row.call_id, []).append(row.cost_usd)
    return {call_id: _total(costs) for call_id, costs in by_call.items()}


def agent_costs(usage: Sequence[UsageRow]) -> list[AgentCost]:
    """One entry per agent with usage, in the order the agents first ran."""
    by_agent: dict[str, list[UsageRow]] = {}
    for row in usage:
        by_agent.setdefault(row.agent, []).append(row)
    return [
        AgentCost(
            agent=agent,
            models=tuple(dict.fromkeys(r.model for r in rows if r.model is not None)),
            turns=len(rows),
            input_tokens=sum(r.input_tokens for r in rows),
            output_tokens=sum(r.output_tokens for r in rows),
            cost_usd=_total(r.cost_usd for r in rows),
        )
        for agent, rows in by_agent.items()
    ]


def time_groups(calls: Sequence[CallOut], now: datetime) -> list[TimeGroup]:
    """The calls' elapsed time: the steps together, then each wait by name."""
    elapsed: dict[str, timedelta] = {}
    if any(call.kind == "step" for call in calls):
        elapsed[STEPS] = timedelta(0)
    for call in calls:
        name = STEPS if call.kind == "step" else call.name
        # `now` is this server's clock and `started_at` the database's, so a
        # call that has just started can appear to start in the future.
        spent = max((call.finished_at or now) - call.started_at, timedelta(0))
        elapsed[name] = elapsed.get(name, timedelta(0)) + spent
    return [TimeGroup(name, spent) for name, spent in elapsed.items()]


def _span(elapsed: timedelta) -> str:
    minutes, seconds = divmod(int(elapsed.total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _cost(cost_usd: Decimal | None) -> str:
    return "\N{EM DASH}" if cost_usd is None else f"${cost_usd:.2f}"


def _tokens(count: int) -> str:
    if count < 1000:
        return str(count)
    if count < 999_500:
        return f"{count / 1000:.0f}k"
    return f"{count / 1_000_000:.1f}M"


def time_split(calls: Sequence[CallOut], now: datetime, *, oob: bool) -> Element:
    groups = time_groups(calls, now)
    content: Node = p(".muted")["No calls yet."]
    if groups:
        content = [
            div(
                ".time-bar",
                role="img",
                aria_label=", ".join(f"{g.name} {_span(g.elapsed)}" for g in groups),
            )[
                (
                    span(
                        f".seg.seg-{index % _PATTERNS}",
                        style=f"flex-grow: {group.elapsed.total_seconds():.0f}",
                    )
                    for index, group in enumerate(groups)
                )
            ],
            ul(".time-legend")[
                (
                    li[
                        span(f".seg.seg-{index % _PATTERNS}", aria_hidden="true"),
                        group.name,
                        " ",
                        span(".mono")[_span(group.elapsed)],
                    ]
                    for index, group in enumerate(groups)
                )
            ],
        ]
    return div("#time-split", hx_swap_oob="true" if oob else False)[content]


def cost_by_agent(usage: Sequence[UsageRow], *, oob: bool) -> Element:
    rows = [
        tr[
            td[strong[agent.agent], div(".mono.muted")[", ".join(agent.models)]],
            td(".num")[str(agent.turns)],
            td(
                ".num",
                title=f"{agent.input_tokens:,} in, {agent.output_tokens:,} out",
            )[f"{_tokens(agent.input_tokens)} / {_tokens(agent.output_tokens)}"],
            td(".num")[_cost(agent.cost_usd)],
        ]
        for agent in agent_costs(usage)
    ]
    return div("#agent-costs", hx_swap_oob="true" if oob else False)[
        table[
            thead[
                tr[
                    th["Agent"],
                    th(".num")["Turns"],
                    th(".num")["Tokens in / out"],
                    th(".num")["Cost"],
                ]
            ],
            tbody[rows or tr[td(".muted", colspan="4")["No agent turns yet."]]],
        ]
    ]


def breakdown(calls: Sequence[CallOut], metrics: RunMetrics) -> Element:
    return div(".run-metrics")[
        section[
            h2["Where the time went"],
            div(".card")[time_split(calls, metrics.now, oob=False)],
        ],
        section[
            h2["Cost by agent"],
            div(".card.flush")[cost_by_agent(metrics.usage, oob=False)],
        ],
    ]


def live(calls: Sequence[CallOut], metrics: RunMetrics) -> Node:
    """The breakdown as out-of-band updates for the run page's poll."""
    return fragment[
        time_split(calls, metrics.now, oob=True),
        cost_by_agent(metrics.usage, oob=True),
    ]
