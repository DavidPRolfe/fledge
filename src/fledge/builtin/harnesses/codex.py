"""Harness for the Codex CLI in `codex exec --json` mode.

The event shapes follow the Codex documentation and the `exec_events.rs` types
in the Codex repository; they have not been checked against a live CLI here.
"""

import json
import logging
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from fledge.harnesses import Turn, TurnResult, Usage, run_cli

logger = logging.getLogger(__name__)

_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)

_TOTALS_FILE = "fledge_codex_usage.json"


class _Envelope(BaseModel):
    type: str


class _ThreadStarted(BaseModel):
    thread_id: str


class _Tokens(BaseModel):
    """Token counts. The input tokens include the cached ones."""

    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


class _TurnCompleted(BaseModel):
    usage: _Tokens | None = None


class _Totals(BaseModel):
    """What a thread has consumed so far, as the harness keeps it between turns."""

    thread_id: str
    tokens: _Tokens


class _ErrorBody(BaseModel):
    message: str


class _TurnFailed(BaseModel):
    error: _ErrorBody


class _AgentMessage(BaseModel):
    type: Literal["agent_message"]
    text: str


class _CommandExecution(BaseModel):
    type: Literal["command_execution"]
    command: str
    exit_code: int | None = None


class _FileUpdate(BaseModel):
    path: str
    kind: str


class _FileChange(BaseModel):
    type: Literal["file_change"]
    changes: list[_FileUpdate]


class _McpToolCall(BaseModel):
    type: Literal["mcp_tool_call"]
    server: str
    tool: str


class _WebSearch(BaseModel):
    type: Literal["web_search"]
    query: str


class _ErrorItem(BaseModel):
    type: Literal["error"]
    message: str


class _OtherItem(BaseModel):
    type: str


_Item = Annotated[
    _AgentMessage
    | _CommandExecution
    | _FileChange
    | _McpToolCall
    | _WebSearch
    | _ErrorItem
    | _OtherItem,
    Field(union_mode="left_to_right"),
]


class _ItemEvent(BaseModel):
    item: _Item


@dataclass
class _Turn:
    thread_id: str | None = None
    final_message: str | None = None
    completed: bool = False
    totals: _Tokens | None = None
    failure: str | None = None
    last_error: str | None = None


def _describe_item(item: _Item) -> str | None:
    match item:
        case _AgentMessage():
            description = item.text
        case _CommandExecution():
            description = f"$ {item.command} (exit {item.exit_code})"
        case _FileChange():
            description = "; ".join(f"{c.kind} {c.path}" for c in item.changes)
        case _McpToolCall():
            description = f"{item.server}.{item.tool}"
        case _WebSearch():
            description = f"search: {item.query}"
        case _ErrorItem():
            description = f"error: {item.message}"
        case _:
            return None
    return description


def _handle_line(line: str, turn: _Turn, on_event: Callable[[str], None]) -> None:
    kind = _Envelope.model_validate_json(line).type
    if kind == "thread.started":
        turn.thread_id = _ThreadStarted.model_validate_json(line).thread_id
    elif kind == "item.completed":
        item = _ItemEvent.model_validate_json(line).item
        if isinstance(item, _AgentMessage):
            turn.final_message = item.text
        description = _describe_item(item)
        if description:
            on_event(description)
    elif kind == "turn.completed":
        turn.completed = True
        turn.totals = _TurnCompleted.model_validate_json(line).usage
    elif kind == "turn.failed":
        turn.failure = _TurnFailed.model_validate_json(line).error.message
    elif kind == "error":
        # Codex also emits this for recoverable problems such as reconnect
        # attempts, so it is reported rather than treated as fatal.
        turn.last_error = _ErrorBody.model_validate_json(line).message
        on_event(f"error: {turn.last_error}")


def _strict_schema(schema: JsonValue) -> JsonValue:
    """Copy of a JSON Schema that OpenAI structured outputs accept.

    Strict mode needs every object to forbid extra properties and to list all
    of its properties as required; pydantic's schemas do neither. Optional
    fields still work because pydantic gives them a schema that allows null.
    """
    if isinstance(schema, list):
        return [_strict_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    strict = {key: _strict_schema(value) for key, value in schema.items()}
    properties = strict.get("properties")
    if strict.get("type") == "object" and isinstance(properties, dict):
        strict["additionalProperties"] = False
        strict["required"] = list(properties)
    return strict


def _earlier_tokens(file: Path, thread_id: str | None) -> _Tokens | None:
    """What the thread had consumed before this turn, or None if unknown."""
    if thread_id is None:
        return _Tokens(input_tokens=0, cached_input_tokens=0, output_tokens=0)
    if not file.exists():
        logger.warning("no usage is on file for codex thread %s", thread_id)
        return None
    earlier = _Totals.model_validate_json(file.read_text())
    if earlier.thread_id != thread_id:
        logger.warning(
            "the usage on file is for codex thread %s, not %s",
            earlier.thread_id,
            thread_id,
        )
        return None
    return earlier.tokens


def _usage(
    turn: Turn, model: str | None, thread_id: str, totals: _Tokens | None
) -> Usage | None:
    """What this turn consumed, or None if the turn.completed event cannot tell.

    The event's `usage` is the thread's running total, which a resumed thread
    carries on from its earlier turns (Codex 0.172.0 source). So the thread's
    totals are kept in the state dir after each turn and taken off the next
    turn's. Codex reports no cost and does not name the model it ran.
    """
    # Codex sends all zeros when it never learned the thread's token counts.
    if totals is None or totals.input_tokens == 0:
        logger.warning("codex reported no usage for thread %s", thread_id)
        return None
    file = turn.state_dir / _TOTALS_FILE
    earlier = _earlier_tokens(file, turn.session_id)
    file.write_text(_Totals(thread_id=thread_id, tokens=totals).model_dump_json())
    if earlier is None:
        return None
    usage = Usage(
        model=model,
        input_tokens=totals.input_tokens - earlier.input_tokens,
        cached_input_tokens=totals.cached_input_tokens - earlier.cached_input_tokens,
        output_tokens=totals.output_tokens - earlier.output_tokens,
        cost_usd=None,
    )
    if min(usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) < 0:
        # The totals went down, so they are not the running totals this
        # relies on (Codex restarts them when it overruns the context window).
        logger.warning(
            "codex thread %s reported less usage than it had before", thread_id
        )
        return None
    return usage


def _turn_result(
    turn: Turn,
    model: str | None,
    progress: _Turn,
    returncode: int,
    stderr_text: str,
) -> TurnResult:
    if progress.failure is not None:
        raise RuntimeError(f"codex turn failed: {progress.failure}")
    if returncode != 0:
        raise RuntimeError(f"codex exited with status {returncode}: {stderr_text}")
    if not progress.completed:
        raise RuntimeError(f"codex never completed the turn: {progress.last_error}")
    if progress.final_message is None:
        raise RuntimeError("codex finished without a final message")
    # A resumed run may not repeat thread.started; the thread is unchanged.
    thread_id = progress.thread_id or turn.session_id
    if thread_id is None:
        raise RuntimeError("codex finished without a thread id")
    if turn.output_schema is None:
        return TurnResult(
            session_id=thread_id,
            final_message=progress.final_message,
            usage=_usage(turn, model, thread_id, progress.totals),
        )
    # With --output-schema the final agent message is the JSON answer.
    try:
        structured = _JSON.validate_json(progress.final_message)
    except ValidationError as err:
        raise RuntimeError(
            f"codex final message is not JSON: {progress.final_message!r}"
        ) from err
    return TurnResult(
        session_id=thread_id,
        final_message=progress.final_message,
        structured=structured,
        usage=_usage(turn, model, thread_id, progress.totals),
    )


def _install_chatgpt_login(codex_home: Path) -> None:
    """Give Codex the ChatGPT login in CODEX_AUTH_JSON, if one is set.

    An auth.json already in CODEX_HOME is kept: Codex rewrites it when it
    refreshes the tokens, and the refreshed copy must carry to later turns.
    """
    login = os.environ.get("CODEX_AUTH_JSON")
    auth_file = codex_home / "auth.json"
    if login is None or auth_file.exists():
        return
    auth_file.touch(mode=0o600)
    auth_file.write_text(login)


@dataclass(frozen=True)
class Codex:
    model: str | None = None
    executable: str = "codex"

    def run_turn(self, turn: Turn, on_event: Callable[[str], None]) -> TurnResult:
        # Options go before `resume` because a resumed run otherwise keeps the
        # working directory it was started with. The trailing "-" makes Codex
        # read the prompt from stdin, so a prompt starting with "-" is safe.
        argv = [
            self.executable,
            "exec",
            "--json",
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "-C",
            str(turn.workdir),
        ]
        if self.model is not None:
            argv += ["--model", self.model]
        _install_chatgpt_login(turn.state_dir)
        progress = _Turn()
        # The schema file goes outside the workdir so it never lands in a commit.
        with tempfile.TemporaryDirectory() as scratch:
            if turn.output_schema is not None:
                schema_file = Path(scratch) / "output_schema.json"
                schema = _strict_schema(dict(turn.output_schema))
                schema_file.write_text(json.dumps(schema))
                # The Codex source declares --output-schema as a global flag,
                # so it should parse before `resume` too. Unverified on the
                # pinned 0.172.0: codex is not installed where this was written.
                argv += ["--output-schema", str(schema_file)]
            if turn.session_id is not None:
                argv += ["resume", turn.session_id]
            argv.append("-")
            # Codex keeps its sessions under CODEX_HOME, so pointing it at
            # state_dir lets a turn in a later container resume them.
            returncode, stderr_text = run_cli(
                argv,
                turn,
                {"CODEX_HOME": str(turn.state_dir)},
                lambda line: _handle_line(line, progress, on_event),
            )
        return _turn_result(turn, self.model, progress, returncode, stderr_text)
