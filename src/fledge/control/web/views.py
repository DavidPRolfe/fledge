"""HTML for the web view, built with htpy and made live with htmx.

Styles live in static/fledge.css.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from htpy import (
    Element,
    Node,
    a,
    body,
    button,
    dd,
    details,
    div,
    dl,
    dt,
    form,
    fragment,
    h1,
    h2,
    head,
    header,
    html,
    img,
    li,
    link,
    main,
    meta,
    nav,
    ol,
    option,
    p,
    script,
    section,
    select,
    span,
    summary,
    table,
    tbody,
    td,
    th,
    thead,
    title,
    tr,
    ul,
)
from htpy import input as input_
from pydantic import BaseModel, Field, JsonValue, TypeAdapter

from fledge import engine
from fledge.agents import AgentRef, Review, TurnOutput, run_turn
from fledge.control.store import CallStatus, RunStatus
from fledge.control.web.schemas import (
    CallOut,
    EventOut,
    GuidanceOut,
    RunDetail,
    RunOut,
)

HTMX_URL = "https://unpkg.com/htmx.org@2.0.11/dist/htmx.min.js"
HTMX_INTEGRITY = (
    "sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"
)

# By default htmx ignores the body of 4xx responses. Swapping them lets the
# page routes answer a bad form with a 422 whose body is the message to show.
_HTMX_CONFIG = json.dumps(
    {
        "responseHandling": [
            {"code": "204", "swap": False},
            {"code": "[23]..", "swap": True},
            {"code": "[45]..", "swap": True, "error": True},
        ]
    }
)

# Cancel responses send this event so the run status refreshes at once instead
# of on the next poll.
REFRESH_EVENT = "refresh"

_POLL_SECONDS = 2
_ACTIVE_STATUSES = ("pending", "running")

_RUN_TURN = engine.ref(run_turn.fn)
_REVIEW = TypeAdapter(Review)
_REVIEW_SCHEMA = _REVIEW.json_schema()
_TURN_OUTPUT = TypeAdapter(TurnOutput)


class _TurnArgs(BaseModel):
    """The arguments `run_turn` is recorded with, as far as the page uses them."""

    agent: AgentRef
    prompt: str
    output_schema: dict[str, JsonValue] | None = Field(alias="schema")


@dataclass(frozen=True)
class AgentTurn:
    """A `run_turn` call, read back from the journal for display."""

    call: CallOut
    agent: str
    harness: str
    prompt: str
    output: TurnOutput | None
    review: Review | None


def agent_turns(calls: Sequence[CallOut]) -> list[AgentTurn]:
    turns = []
    for call in calls:
        if call.function != _RUN_TURN:
            continue
        args = _TurnArgs.model_validate(call.args)
        output = (
            None if call.result is None else _TURN_OUTPUT.validate_python(call.result)
        )
        review = None
        if (
            output is not None
            and output.structured is not None
            and args.output_schema == _REVIEW_SCHEMA
        ):
            review = _REVIEW.validate_python(output.structured)
        turns.append(
            AgentTurn(
                call=call,
                agent=args.agent.name,
                harness=args.agent.harness_type.rpartition(":")[2],
                prompt=args.prompt,
                output=output,
                review=review,
            )
        )
    return turns


def default_agent(turns: Sequence[AgentTurn]) -> str | None:
    """The agent a run page opens on: the one running, else the latest."""
    for turn in reversed(turns):
        if turn.call.status == "running":
            return turn.agent
    return turns[-1].agent if turns else None


def _result_text(result: JsonValue) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def _is_web_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def _link_or_text(value: JsonValue) -> Node:
    if isinstance(value, str) and _is_web_url(value):
        return a(href=value)[value]
    return _result_text(value)


def _source(run: RunOut) -> Element:
    """Where the run's work came from: the trigger's label, the item's ref and a link."""
    parts = [span(".source-kind")[run.source_label]]
    if run.ref is not None:
        parts.append(span(".source-ref", title=run.ref)[run.ref])
    # Triggers are operator code, so a URL with another scheme is shown as
    # nothing rather than trusted as a link.
    if run.url is not None and _is_web_url(run.url):
        return a(".source", href=run.url)[parts]
    return span(".source")[parts]


def _started_by(run: RunOut) -> str:
    return "Picked up automatically" if run.origin == "poll" else "Launched by hand"


def _full_time(value: datetime) -> str:
    return value.isoformat(sep=" ", timespec="seconds")


def _time(value: datetime | None) -> Node:
    """A short timestamp for tables, with the full one on hover."""
    if value is None:
        return "-"
    return span(title=_full_time(value))[value.strftime("%m-%d %H:%M:%S")]


def _duration(start: datetime | None, end: datetime | None) -> str:
    if start is None or end is None:
        return "-"
    minutes, seconds = divmod(int((end - start).total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _pill(status: RunStatus | CallStatus) -> Element:
    return span(f".pill.pill-{status}")[status]


def _page(page_title: str, content: Node) -> Element:
    return html(lang="en")[
        head[
            meta(charset="utf-8"),
            meta(name="viewport", content="width=device-width, initial-scale=1"),
            meta(name="htmx-config", content=_HTMX_CONFIG),
            title[page_title],
            link(rel="stylesheet", href="/static/fledge.css"),
            script(src=HTMX_URL, integrity=HTMX_INTEGRITY, crossorigin="anonymous"),
        ],
        body[
            header(".topbar")[
                div[
                    a(".brand", href="/")[
                        img(src="/static/logo.svg", alt=""), "fledge"
                    ],
                    nav[a(href="/")["Runs"]],
                ]
            ],
            main[content],
        ],
    ]


def index_page(runs: Sequence[RunOut], workflows: Sequence[str]) -> Element:
    rows = [
        tr[
            td[a(".run-title", href=f"/runs/{run.id}")[run.title], _source(run)],
            td[_pill(run.status)],
            td(".mono")[run.workflow],
            td[
                span(".mono")[_time(run.created_at)],
                div(".muted.small")[_started_by(run)],
            ],
            td(".mono")[_duration(run.started_at, run.finished_at)],
        ]
        for run in runs
    ]
    return _page(
        "fledge",
        [
            div(".page-head")[
                h1["Runs ", span(".muted")[str(len(runs))]],
                form("#launch", hx_post="/runs", hx_target="#launch-error")[
                    select(name="workflow", required=True)[
                        (option(value=name)[name] for name in workflows)
                    ],
                    input_(name="ref", placeholder="ticket ref", required=True),
                    button(type="submit")["Launch run"],
                ],
            ],
            p("#launch-error.error"),
            div(".card.flush")[
                table[
                    thead[
                        tr[
                            th["Run"],
                            th["Status"],
                            th["Workflow"],
                            th["Created"],
                            th["Duration"],
                        ]
                    ],
                    tbody[rows or tr[td(".muted", colspan="5")["No runs yet."]]],
                ],
            ],
        ],
    )


@dataclass(frozen=True)
class _View:
    """Where the page is: the run, the agent it shows and what it has rendered."""

    run_id: UUID
    agent: str | None
    cursor: int
    shown_turns: int

    def agent_href(self, agent: str) -> str:
        return f"/runs/{self.run_id}?{urlencode({'agent': agent})}"

    def live_href(self) -> str:
        query: dict[str, str | int] = {"after": self.cursor}
        if self.agent is not None:
            query |= {"agent": self.agent, "shown": self.shown_turns}
        return f"/runs/{self.run_id}/live?{urlencode(query)}"


def _run_status(run: RunOut, view: _View) -> Element:
    """The part of the run page that polls for changes while the run is active.

    Each response replaces this element, carrying the event cursor and the
    count of turns shown forward, and dropping the timer once the run has
    finished.
    """
    active = run.status in _ACTIVE_STATUSES
    trigger = f"{REFRESH_EVENT} from:body"
    if active:
        trigger = f"every {_POLL_SECONDS}s, {trigger}"
    facts: dict[str, Node] = {
        "workflow": run.workflow,
        "created": _time(run.created_at),
        "started": _time(run.started_at),
        "finished": _time(run.finished_at),
        "duration": _duration(run.started_at, run.finished_at),
    }
    return div(
        "#run-status.card",
        hx_get=view.live_href(),
        hx_trigger=trigger,
        hx_swap="outerHTML",
        hx_sync="this:drop",
    )[
        dl(".facts")[
            div[
                dt["status"],
                dd[
                    span(f"#status.pill.pill-{run.status}")[run.status],
                    " ",
                    span(
                        "#cancel-requested.muted",
                        hidden=not (active and run.cancel_requested),
                    )["(cancel requested)"],
                ],
            ],
            (div[dt[label], dd(".mono")[value]] for label, value in facts.items()),
            div[
                button(
                    class_="danger",
                    hx_post=f"/runs/{run.id}/cancel",
                    hx_target="#cancel-message",
                    # Without this it inherits outerHTML from #run-status and
                    # the empty success response would delete the message.
                    hx_swap="innerHTML",
                    id="cancel",
                    type="button",
                    hidden=not active,
                )["Cancel run"],
            ],
        ],
        p("#run-error.error")[run.error or ""],
    ]


def _badge(turn: AgentTurn) -> Element:
    if turn.review is not None and turn.call.status == "succeeded":
        if turn.review.approved:
            return span(".pill.pill-approved")["approved"]
        return span(".pill.pill-changes")["changes"]
    return _pill(turn.call.status)


def _agent_list(turns: Sequence[AgentTurn], view: _View, *, oob: bool) -> Element:
    by_agent: dict[str, list[AgentTurn]] = {}
    for turn in turns:
        by_agent.setdefault(turn.agent, []).append(turn)
    items = [
        li[
            a(
                href=view.agent_href(agent),
                aria_current="page" if agent == view.agent else False,
            )[
                span(".agent-name")[agent],
                _badge(own[-1]),
                span(".agent-calls.muted")[
                    own[0].harness,
                    " · ",
                    ", ".join(f"#{t.call.position}" for t in own),
                ],
            ]
        ]
        for agent, own in by_agent.items()
    ]
    return ul("#agents.agents", hx_swap_oob="true" if oob else False)[
        items or li(".muted")["No agents yet."]
    ]


def _turn_meta(turn: AgentTurn, *, oob: bool) -> Element:
    call = turn.call
    return span(
        f"#call-{call.id}-meta.turn-meta", hx_swap_oob="true" if oob else False
    )[
        _pill(call.status),
        " ",
        _time(call.started_at),
        " · ",
        _duration(call.started_at, call.finished_at),
    ]


def _turn_outcome(turn: AgentTurn, *, oob: bool) -> Element:
    call = turn.call
    content: list[Node] = []
    if call.status == "running":
        content.append(p(".muted.working")[f"Call #{call.position} is running"])
    if call.error:
        content.append(p(".error")[call.error])
    if turn.output is not None:
        content.append(
            div(".final")[
                span(".label")["Final message"],
                div(".bubble")[turn.output.message],
            ]
        )
    if turn.review is not None:
        verdict = "approved" if turn.review.approved else "changes"
        content.append(
            div(f".review.review-{verdict}")[
                span(".label")[
                    f"Review · approved: {str(turn.review.approved).lower()}"
                ],
                ul[(li[comment] for comment in turn.review.comments)],
            ]
        )
    return div(f"#call-{call.id}-outcome", hx_swap_oob="true" if oob else False)[
        content
    ]


def _activity_lines(events: Sequence[EventOut]) -> list[Element]:
    return [li(title=_full_time(event.at))[event.message] for event in events]


def _turn_block(turn: AgentTurn, events: Sequence[EventOut], *, open_: bool) -> Element:
    call = turn.call
    return details(f"#call-{call.id}.turn", open=open_)[
        summary[
            span(".mono")[f"Call #{call.position}"],
            _turn_meta(turn, oob=False),
        ],
        div(".prompt")[span(".label")["Prompt"], turn.prompt],
        ol(f"#call-{call.id}-activity.activity")[_activity_lines(events)],
        _turn_outcome(turn, oob=False),
    ]


def _agent_events(events: Sequence[EventOut], call_id: UUID) -> list[EventOut]:
    return [e for e in events if e.kind == "agent" and e.call_id == call_id]


def _thread(
    turns: Sequence[AgentTurn], events: Sequence[EventOut], view: _View
) -> Element:
    if view.agent is None:
        return section(".thread-pane.card")[
            p(".muted")["No agent has run yet. Its conversation appears here."]
        ]
    mine = [t for t in turns if t.agent == view.agent]
    return section(".thread-pane.card")[
        h2(".thread-head")[view.agent],
        div("#thread")[
            (
                _turn_block(
                    turn,
                    _agent_events(events, turn.call.id),
                    open_=index == len(mine) - 1,
                )
                for index, turn in enumerate(mine)
            )
        ],
    ]


def _calls_list(calls: Sequence[CallOut], view: _View, *, oob: bool) -> Element:
    turns = {t.call.id: t for t in agent_turns(calls)}
    rows = []
    for call in calls:
        turn = turns.get(call.id)
        name: Node = (
            call.name
            if turn is None
            else a(href=view.agent_href(turn.agent))[call.name]
        )
        rows.append(
            li[
                span(".mono.muted")[f"#{call.position}"],
                span(".mono.call-name")[name],
                span(".call-status")[
                    _pill(call.status) if turn is None else _badge(turn),
                    " ",
                    span(".mono.muted")[_duration(call.started_at, call.finished_at)],
                ],
                (
                    div(".call-result.mono")[_link_or_text(call.result)]
                    if turn is None and call.result is not None
                    else None
                ),
                div(".error")[call.error] if call.error else None,
            ]
        )
    return ol("#calls.calls", hx_swap_oob="true" if oob else False)[
        rows or li(".muted")["No calls yet."]
    ]


def _guidance_list(guidance: Sequence[GuidanceOut], *, oob: bool) -> Element:
    if not guidance:
        return p("#guidance.muted", hx_swap_oob="true" if oob else False)[
            "Comments on the issue reach the agents as guidance."
        ]
    return ul("#guidance", hx_swap_oob="true" if oob else False)[
        (
            li[
                span(".mono.muted")[f"{item.author}/{item.source}"],
                " ",
                item.body,
                " ",
                span(".muted")["delivered" if item.delivered else "not delivered"],
            ]
            for item in guidance
        )
    ]


def _event_lines(events: Sequence[EventOut]) -> list[Element]:
    """Run events other than agent output, which belongs in the agent threads."""
    return [
        div[f"{_full_time(event.at)} [{event.kind}] {event.message}"]
        for event in events
        if event.kind != "agent"
    ]


def _cursor(events: Sequence[EventOut], after: int) -> int:
    return events[-1].id if events else after


def run_page(
    detail: RunDetail, events: Sequence[EventOut], agent: str | None
) -> Element:
    """The run page, showing `agent`'s conversation, or the default agent's."""
    run = detail.run
    turns = agent_turns(detail.calls)
    names = {t.agent for t in turns}
    shown = agent if agent in names else default_agent(turns)
    view = _View(
        run.id,
        shown,
        _cursor(events, 0),
        sum(1 for t in turns if t.agent == shown),
    )
    return _page(
        f"{run.title} - fledge",
        [
            h1[run.title],
            p(".run-source")[_source(run), span(".muted")[_started_by(run)]],
            _run_status(run, view),
            p("#cancel-message.error"),
            div(".run-grid")[
                nav(".agents-pane.card.flush", aria_label="Agents")[
                    h2["Agents"], _agent_list(turns, view, oob=False)
                ],
                _thread(turns, events, view),
                div(".side-pane")[
                    section[
                        h2["Calls"],
                        div(".card.flush")[_calls_list(detail.calls, view, oob=False)],
                    ],
                    section[
                        h2["Guidance"],
                        div(".card")[_guidance_list(detail.guidance, oob=False)],
                    ],
                    section[
                        h2["Events"],
                        div("#events.card.log")[_event_lines(events)],
                    ],
                ],
            ],
        ],
    )


def run_live(
    detail: RunDetail,
    events: Sequence[EventOut],
    after: int,
    agent: str | None,
    shown_turns: int,
) -> Node:
    """What the polling element receives: itself, plus out-of-band updates.

    Turns of `agent` already on the page get their new activity appended and
    their status and outcome replaced; turns past `shown_turns` are added.
    """
    turns = agent_turns(detail.calls)
    mine = [t for t in turns if t.agent == agent]
    view = _View(detail.run.id, agent, _cursor(events, after), len(mine))
    updates: list[Node] = []
    for turn in mine[:shown_turns]:
        new_lines = _activity_lines(_agent_events(events, turn.call.id))
        if new_lines:
            updates.append(
                ol(hx_swap_oob=f"beforeend:#call-{turn.call.id}-activity")[new_lines]
            )
        updates.append(_turn_meta(turn, oob=True))
        updates.append(_turn_outcome(turn, oob=True))
    added = [
        _turn_block(turn, _agent_events(events, turn.call.id), open_=True)
        for turn in mine[shown_turns:]
    ]
    if added:
        updates.append(div(hx_swap_oob="beforeend:#thread")[added])
    return fragment[
        _run_status(detail.run, view),
        _agent_list(turns, view, oob=True),
        _calls_list(detail.calls, view, oob=True),
        _guidance_list(detail.guidance, oob=True),
        div(hx_swap_oob="beforeend:#events")[_event_lines(events)],
        updates,
    ]
