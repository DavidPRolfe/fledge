"""Merges pull requests that Jev rates as low risk.

One run follows each pull request from the first commit that is out of draft
with passing checks. Jev, TypeSafe AI's System One model, rates the change, and
rates it again after every push that passes its checks. The workflow keeps one
comment on the pull request up to date with the rating, and merges when the
rating is low and Jev is confident. Anything else, including a change too
large for Jev to read, is left for a person to review.

Jev is called from `assess_risk`, a custom step. Add TYPESAFE_API_KEY to
`.env` and to FLEDGE_STEP_SECRETS so the step can read it.
"""

import os
from typing import Literal

import httpx
from pydantic import BaseModel, JsonValue

from fledge import Run, StepContext, step, workflow
from fledge.builtin.github import (
    PullRequest,
    checkout_pull_request,
    comment,
    each_push,
    merge,
)
from fledge.builtin.triggers import GitHubPullRequests
from fledge.git import git

JEV_URL = "https://api.typesafe.ai/v1/systemone"
MIN_CONFIDENCE = 0.8
TOO_LARGE = (
    "**Risk: not rated**\n\n"
    "This change is too large to rate, so it is left for a person to review."
)

RISK_LEVELS = {
    "low": (
        "Docs or tests only, or a change scoped to one area whose behaviour "
        "changes are covered by tests. Touches no authentication, "
        "authorisation, secrets, database schema, data migration, or build, "
        "CI or deploy configuration."
    ),
    "medium": (
        "Changes behaviour without tests that cover it, or spans several "
        "unrelated areas."
    ),
    "high": (
        "Touches authentication, authorisation or secrets, changes a database "
        "schema or migrates data, or changes build, CI or deploy configuration."
    ),
}
SIGNALS = {
    "auth": "Touches authentication, authorisation or secrets",
    "data": "Changes a database schema or migrates data",
    "deploy": "Changes build, CI or deploy configuration",
    "untested": "Changes behaviour without tests that cover it",
    "broad": "Spans several unrelated areas",
}


class Assessment(BaseModel):
    commit: str
    model: str
    level: Literal["low", "medium", "high"]
    confidence: float
    probabilities: dict[str, float]
    signals: dict[str, float]
    """How likely each of SIGNALS is true of the change, from 0 to 1."""


class _Level(BaseModel):
    choice: Literal["low", "medium", "high"]
    confidence: float
    probabilities: dict[str, float]


class _Signal(BaseModel):
    noul: float


class _Response(BaseModel):
    model: str
    answers: dict[str, JsonValue]


class _Rejection(BaseModel):
    detail: JsonValue


def _too_large(response: httpx.Response) -> bool:
    if response.status_code != httpx.codes.BAD_REQUEST:
        return False
    detail = _Rejection.model_validate_json(response.content).detail
    return (
        isinstance(detail, dict) and detail.get("error_type") == "max_tokens_exceeded"
    )


@step
def assess_risk(ctx: StepContext, pr: PullRequest) -> Assessment | None:
    """Ask Jev how risky the pull request's change is to merge.

    Returns None when the change is too large for Jev to read.
    """
    changed = f"origin/{pr.repo.base}...HEAD"
    questions: dict[str, object] = {
        "risk": {
            "type": "choice",
            "instructions": "How risky is it to merge this pull request unreviewed?",
            "criteria": RISK_LEVELS,
        }
    }
    for name, statement in SIGNALS.items():
        questions[name] = {"type": "noul", "instructions": f"{statement}."}
    response = httpx.post(
        JEV_URL,
        headers={"Authorization": f"Bearer {os.environ['TYPESAFE_API_KEY']}"},
        json={
            "model": "jev-latest",
            "state": {
                "title": ctx.work.title,
                "description": ctx.work.body,
                # Paths carry signal the diff alone does not: one line under
                # migrations/ matters more than a hundred under docs/.
                "files": git(pr.repo.path, "diff", "--numstat", changed),
                "diff": git(pr.repo.path, "diff", changed),
            },
            "questions": questions,
        },
        timeout=60,
    )
    if _too_large(response):
        ctx.log(f"{pr.url} is too large for Jev to rate")
        return None
    response.raise_for_status()
    answered = _Response.model_validate_json(response.content)
    level = _Level.model_validate(answered.answers["risk"])
    ctx.log(f"Jev rated {pr.url} {level.choice}, confidence {level.confidence:.2f}")
    return Assessment(
        commit=git(pr.repo.path, "rev-parse", "HEAD"),
        model=answered.model,
        level=level.choice,
        confidence=level.confidence,
        probabilities=level.probabilities,
        signals={
            name: _Signal.model_validate(answered.answers[name]).noul
            for name in SIGNALS
        },
    )


def explain(assessment: Assessment, *, merging: bool) -> str:
    levels = " | ".join(RISK_LEVELS)
    odds = " | ".join(f"{assessment.probabilities[name]:.0%}" for name in RISK_LEVELS)
    signals = "\n".join(
        f"- {SIGNALS[name]}: {likelihood:.0%}"
        for name, likelihood in assessment.signals.items()
    )
    outcome = (
        "Merging automatically."
        if merging
        else (
            "Left for a person to review: merging automatically needs a low "
            f"rating with confidence of at least {MIN_CONFIDENCE:.0%}."
        )
    )
    return (
        f"**Risk: {assessment.level}** (confidence {assessment.confidence:.0%})\n\n"
        f"| {levels} |\n| {' | '.join('---' for _ in RISK_LEVELS)} |\n| {odds} |\n\n"
        f"{signals}\n\n"
        f"{outcome}\n\n"
        f"Rated by {assessment.model} at {assessment.commit[:7]}."
    )


@workflow(trigger=GitHubPullRequests(repo="owner/name"))
def jev_automerge(run: Run) -> None:
    pr = checkout_pull_request(run.work)
    for _ in each_push(pr):
        assessment = assess_risk(pr)
        if assessment is None:
            comment(pr, TOO_LARGE, key="risk")
            continue

        merging = assessment.level == "low" and assessment.confidence >= MIN_CONFIDENCE
        comment(pr, explain(assessment, merging=merging), key="risk")
        if merging:
            merge(pr)
